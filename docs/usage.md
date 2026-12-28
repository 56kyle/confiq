# Usage

`confiq` computes typed configuration by passing a schema and an ordered list of sources to `load()`, `load_async()`, `explain()`, or `explain_async()`.

For the full specification, see [design.md](design.md). For the generated API reference, see [reference.md](reference.md).

## Schemas

`confiq` validates merged source data into one of four schema shapes:

- **Pydantic `BaseModel`** (or Pydantic `@dataclass`) — full validation, defaults, and automatic masking for `SecretStr`, `SecretBytes`, and `Secret[T]`.
- **Stdlib `@dataclass`** — validated via Pydantic `TypeAdapter`.
- **`TypedDict`** — validated via Pydantic `TypeAdapter` (use `typing_extensions.TypedDict` on Python < 3.12).
- **Schemaless (`SchemalessConfig`)** — returns a read-only `SchemalessConfig` mapping with nested subscript access:

```python
from confiq import EnvSource, FileSource, SchemalessConfig, load

raw = load(SchemalessConfig, sources=[FileSource("config.toml", required=False), EnvSource("APP")])
host = raw["database"]["host"]
```

## Sources and Precedence

Sources merge in list order from **lowest to highest precedence**. Later sources override earlier sources at each leaf path, and lists replace rather than concatenate.

Built-in sources:

- `MemorySource(data, *, name="memory", profile=None)` — immutable in-memory mapping for defaults, overrides, and tests.
- `MutableMemorySource(data=None, *, name="memory", profile=None)` — thread-safe mutable in-memory mapping (`replace()`, deep-merging `update()`, `clear()`) for dynamic overrides and `ConfigHandle` reload tests.
- `FileSource(path, loader=None, *, required=True, profile=None, storage_options=None)` — reads local files via `pathlib` (JSON built in; TOML built in via `tomllib` on Python 3.11+ or `confiq[toml]` on 3.10; YAML via `confiq[yaml]`) or remote URIs via `fsspec` (`[remote]`, `[s3]`, `[gcs]`, `[adl]`).
- `EnvSource(prefix, delimiter="__", *, aliases=None, profile=None)` — reads `os.environ` variables starting with `<prefix><delimiter>` (for example, `EnvSource("MYAPP")` maps `MYAPP__DATABASE__HOST` to `database.host`). Do not include a trailing underscore in `prefix`.
- `DotenvSource(path=".env", *, prefix="", delimiter="__", aliases=None, required=False, profile=None)` — reads `.env` files (`confiq[dotenv]`) with optional `prefix`, custom `delimiter`, and `aliases` matching `EnvSource`.
- `AwsSecretsManagerSource(secret_id, ...)` — reads a structured secret from AWS Secrets Manager (`confiq[aws]`).
- `ArgparseSource`, `ClickSource` (`confiq[click]`), and `TyperSource` (`confiq[typer]`) — capture only CLI arguments the user explicitly set.

### Mapping Non-Prefixed Environment Variables (`aliases`)

Use `aliases` on `EnvSource` or `DotenvSource` when an external variable name does not match your app prefix. Keys are dotted schema paths and values are external variable names (`{"dotted.path": "ENV_VAR"}`):

```python
from confiq import DotenvSource, EnvSource

sources = [
    DotenvSource(".env", prefix="MYAPP", aliases={"database.url": "DATABASE_URL"}),
    EnvSource("MYAPP", aliases={"database.url": "DATABASE_URL", "port": "PORT"}),
]
```

Alias targets are validated against the schema path table so typos fail loudly during resolution.

### Profiles

Every source accepts an optional `profile` tag. When `load(..., profile="prod")` runs, sources tagged with a different profile are skipped, while untagged sources (`profile=None`) always participate.

## Custom Parsers and Secrets

Attach a custom string parser to a field with `typing.Annotated` and `ConfigField`. `ConfigField` runs only on raw string values from sources before Pydantic validation:

```python
from typing import Annotated

from pydantic import BaseModel, SecretStr

from confiq import ConfigField


def parse_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


class Settings(BaseModel):
    allowed_hosts: Annotated[list[str], ConfigField(parser=parse_csv)] = []
    api_key: SecretStr
```

Mark sensitive fields with Pydantic's `SecretStr`, `SecretBytes`, or `Secret[T]`. `confiq` masks those fields in `explain()` output and redacts raw values from validation and parser exceptions.

## CLI Integration

CLI sources map explicitly set arguments onto schema leaves by convention (`--database-host` / `database_host` -> `database.host`). Use `ConfigBind("dotted.path")` to map a parameter whose name differs from its schema path, or `ConfigBind(None)` to exclude a flag from configuration.

### Typer

```python
from typing import Annotated

import typer
from pydantic import BaseModel

from confiq import ConfigBind, EnvSource, TyperSource, load


class Database(BaseModel):
    host: str = "localhost"
    port: int = 5432


class Settings(BaseModel):
    database: Database = Database()
    debug: bool = False


app = typer.Typer()


@app.command()
def main(
    database_host: Annotated[str | None, typer.Option()] = None,
    db_port: Annotated[int | None, typer.Option(), ConfigBind("database.port")] = None,
    verbose: Annotated[bool, typer.Option(), ConfigBind(None)] = False,
) -> None:
    settings = load(Settings, sources=[EnvSource("APP"), TyperSource()])
    typer.echo(f"{settings.database.host}:{settings.database.port} (verbose={verbose})")
```

`TyperSource` reads Typer's active context (`typer._click` on Typer >= 0.26, or `click.globals` on older releases). You can also pass `ctx: typer.Context` explicitly via `TyperSource(context=ctx)`.

### Click

```python
import click
from pydantic import BaseModel

from confiq import ClickSource, EnvSource, load


class Settings(BaseModel):
    host: str = "localhost"
    port: int = 8080


@click.command()
@click.option("--host", default=None)
@click.option("--port", type=int, default=None)
def main(host: str | None, port: int | None) -> None:
    settings = load(Settings, sources=[EnvSource("APP"), ClickSource()])
    click.echo(f"{settings.host}:{settings.port}")
```

## Resolution Specs and Observability

Bundle a schema, source list, profile, and plugins into an immutable `ResolutionSpec` to compose overrides and reuse the same configuration across `spec.load()`, `spec.explain()`, `ConfigHandle`, and `LazyConfig.from_spec()`.

`spec.with_overrides()` accepts nested dictionaries (`{"database": {"host": "test-db"}}`) or top-level dotted shorthand (`{"database.host": "test-db"}`). Keys inside nested dictionaries stay untouched so literal dots in mapping fields (such as Kubernetes labels) are preserved:

```python
from confiq import EnvSource, FileSource, ResolutionSpec

spec = ResolutionSpec(
    Settings,
    sources=[
        FileSource("config.toml", required=False),  # lowest precedence
        EnvSource("APP"),                           # highest precedence
    ],
)

settings = spec.load()
report = spec.explain()
print(report)

test_settings = spec.with_overrides({"database.host": "test-db", "debug": True}).load()
```

## Writing Custom Sources

Implement `SyncSource` or `AsyncSource` (both exported from `confiq`) by defining `name`, `profile`, and `fetch()` or `fetch_async()`. No base class is required:

```python
from collections.abc import Mapping
from typing import Any

from confiq import AsyncSource, load_async


class RemoteFlagSource:
    def __init__(self, endpoint: str, *, profile: str | None = None) -> None:
        self._endpoint = endpoint
        self._profile = profile

    @property
    def name(self) -> str:
        return f"flags:{self._endpoint}"

    @property
    def profile(self) -> str | None:
        return self._profile

    async def fetch_async(self) -> Mapping[str, Any]:
        return {"debug": True}


source: AsyncSource = RemoteFlagSource("https://flags.internal")
settings = await load_async(Settings, sources=[source])
```

## Async Loading and Live Reload

- Use `await load_async(...)` / `await spec.load_async()` or `await explain_async(...)` / `await spec.explain_async()` whenever the source list includes an `AsyncSource`. Sync entry points reject async-only sources and point to their async counterparts.
- Use `ConfigHandle(spec)` (or `await ConfigHandle.create_async(spec)`) from `confiq[reload]` for runtime reload. `ConfigHandle` requires a recursively frozen schema (`ConfigDict(frozen=True)` or `@dataclass(frozen=True)` on the root and all nested schema structs).
- Read the active immutable snapshot via `handle.current`.
- Register reload callbacks with `disconnect = handle.on_reload(subscriber)`, where `subscriber(old, new)` receives the previous and new snapshots. `on_reload()` holds a strong reference by default so lambdas and local closures stay active until `disconnect()` runs; pass `weak=True` for opt-in weak-reference auto-unsubscription.

## Ambient Access (`LazyConfig`)

Applications that want a module-level `config` name while still binding CLI arguments in an entry point can use `LazyConfig`. `LazyConfig` does not auto-load on first attribute access; bind it with `bind()`, `bind_value()`, or `bound_to()` before reading `config`.

Use `config_handle.override(data)` for scoped test overrides. It supports both `with` and `async with`, accepts top-level dotted keys, stacks nested override blocks, and stays isolated to that handle and thread/task:

```python
from confiq import ClickSource, EnvSource, FileSource, LazyConfig

config_handle = LazyConfig(
    Settings,
    sources=[FileSource("config.toml", required=False), EnvSource("APP")],
)
config = config_handle.value  # proxy typed as Settings

# In the application entry point:
config_handle.bind(ClickSource())

# In tests (zero mocking, restores prior state on exit):
with config_handle.bound_to(Settings(database=Database(host="test-host"))):
    with config_handle.override({"database.port": 6432}):
        with config_handle.override({"debug": True}):
            assert config.database.port == 6432
            assert config.debug is True
```

## Extending `confiq` (Plugins and Custom Adapters)

Custom schema adapters and pluggy hooks live under `confiq.plugins` (`ConfiqSpec`, `SchemaAdapter`, `hookimpl`, `FieldAnnotations`, `FetchedEntry`, `Provenance`, `Plugins`). Pass plugin instances via `plugins=(MyPlugin(),)` on `ResolutionSpec`, `load()`, `explain()`, or `LazyConfig`.
