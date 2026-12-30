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
- `EnvSource(prefix=None, delimiter="__", *, aliases=None, profile=None)` — reads `os.environ` variables starting with `<prefix><delimiter>` (for example, `EnvSource("MYAPP")` maps `MYAPP__DATABASE__HOST` to `database.host`), or pass `prefix=None` with `aliases` to read only named unprefixed variables without scanning ambient host variables. Empty `prefix=""` is rejected. Do not include a trailing underscore in `prefix`.
- `DotenvSource(path=".env", *, prefix="", delimiter="__", aliases=None, required=False, profile=None)` — reads `.env` files (`confiq[dotenv]`) with optional `prefix`, custom `delimiter`, and `aliases` matching `EnvSource`.
- `SecretDirSource(path="/run/secrets", *, prefix="", delimiter="__", aliases=None, required=False, strip_newlines=True, encoding="utf-8", profile=None)` — reads Docker/Kubernetes file-mounted secrets using stdlib `pathlib` (follows file symlinks, skips dot-prefixed metadata such as Kubernetes `..data`, strips trailing `\r\n` by default, and supports `prefix`, `delimiter`, and `aliases`).
- `AwsSecretsManagerSource(secret_id, ...)` — reads a structured secret from AWS Secrets Manager (`confiq[aws]`).
- `ArgparseSource`, `ClickSource` (`confiq[click]`), and `TyperSource` (`confiq[typer]`) — capture only CLI arguments the user explicitly set.

When typing a helper that returns a mixed list of sync sources and CLI binding sources (for example, `FileSource`, `EnvSource`, and `TyperSource`), annotate it with `SyncCapableSource` (exported from `confiq` and `confiq.source`). Use `Source` when the list may also include an `AsyncSource` for `ResolutionSpec` or `load_async()`.

### Mapping Non-Prefixed Environment Variables (`aliases`)

Use `aliases` on `EnvSource`, `DotenvSource`, or `SecretDirSource` when an external variable or secret filename does not match your app prefix. Keys are dotted schema paths and values are external names (`{"dotted.path": "EXTERNAL_NAME"}`):

```python
from confiq import DotenvSource, EnvSource, SecretDirSource

sources = [
    DotenvSource(".env", prefix="MYAPP", aliases={"database.url": "DATABASE_URL"}),
    SecretDirSource("/run/secrets", aliases={"database.password": "db-password"}),
    EnvSource("MYAPP", aliases={"database.url": "DATABASE_URL", "port": "PORT"}),
]

# Unprefixed 12-factor apps: omit prefix (defaults to None) to read only declared vars
# without scanning ambient host os.environ (safe with ConfigDict(extra="forbid")):
env_only = EnvSource(aliases={"database.url": "DATABASE_URL", "port": "PORT"})
```

Alias targets are validated against the schema path table so typos fail loudly during resolution. Aliased external names are excluded from the convention scan (so they do not emit duplicate extra keys), and if both an alias and a prefixed variable target the same path, the explicit alias wins.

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

`TyperSource` reads Typer's active context (`typer._click` on Typer >= 0.26, or `click.globals` on older releases) and captures explicitly set options across both parent callbacks/groups and the active subcommand (subcommand options override parent options on collision). You can also pass `ctx: typer.Context` explicitly via `TyperSource(context=ctx)`.

Because `TyperSource` and `ClickSource` read option values from the framework context rather than local variables, strict linters or type checkers may flag config-bound parameters as unused; silence that with `_ = (database_host, db_port)` in the command body.

#### Showing Defaults in `--help`

Because `ClickSource` and `TyperSource` inspect Click's `ParameterSource` (ignoring `DEFAULT` and `DEFAULT_MAP`) rather than comparing values to `None`, you have two options for displaying defaults in `--help`:

- Keep `= None` to avoid duplicating defaults and pass a display label with `show_default="5432"` (or `show_default="from config/env"`).
- Or pass the schema default directly to the option (for example, `port: Annotated[int, typer.Option()] = 5432`): omitted flags still yield to config files and environment variables, while an explicit `--port 5432` on the command line still overrides them. *(This applies to Click and Typer only; `ArgparseSource` compares against `parser.get_default()` and should keep `default=None` or `argparse.SUPPRESS`.)*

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
report = spec.explain()  # Explanation[Settings]
print(report)

host_origin = report["database.host"]  # O(1) lookup by exact FieldOrigin.path (supports dotted dict keys)
maybe_origin = report.get("database.port")
if "debug" in report:
    ...

for entry in report.entries:  # tuple[FieldOrigin, ...]
    # entry.path, entry.value (masked if is_secret), entry.source, entry.shadowed, entry.is_secret
    ...

test_settings = spec.with_overrides({"database.host": "test-db", "debug": True}).load()
```

## Writing Custom Sources

Implement `SyncSource` or `AsyncSource` (exported from `confiq` alongside the shared `Source` base protocol) by defining `name`, `profile`, and `fetch()` or `fetch_async()`. No base class is required. Return a nested config-path mapping (`{"database": {"host": "..."}}`; dotted keys are not auto-expanded on custom sources), and raise `SourceError` or `SourceNotFoundError` on fetch failures. Custom flat sources that support schema-validated aliases can also implement `confiq.source.AliasedSource`.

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
- Register reload callbacks with `disconnect = handle.on_reload(subscriber)`, where `subscriber(old, new)` receives the previous and new snapshots. `on_reload()` accepts both sync callables (run inline) and `async def` coroutines (awaited concurrently under `reload_async()`; registering an async subscriber causes sync `reload()` to raise `RuntimeError` pointing to `reload_async()`). Callbacks are held strongly by default so lambdas and local closures stay active until `disconnect()` runs; pass `weak=True` for opt-in weak-reference auto-unsubscription.

## Ambient Access (`LazyConfig`)

Applications that want a module-level `config` name while still binding CLI arguments in an entry point can use `LazyConfig`. `LazyConfig` does not auto-load on first attribute access; dereferencing `config` while unbound raises `UnboundConfigError` (which inherits from both `ConfiqError` and `AttributeError`, so `hasattr()` / `getattr(..., default)` probes stay safe). Bind it with `bind(*extra_sources)`, `bind_spec(spec)`, `bind_value(value)`, or the scoped context manager `bound_to(value_or_spec)`. Check binding status via `config_handle.bound` and clear bound state with `config_handle.reset()`.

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

## Error Handling and Diagnostics

All runtime configuration errors inherit from `ConfiqError` (exported from `confiq` and `confiq.exceptions`):

- `SourceError` — a source failed to read or decode its input (`SourceNotFoundError` when a required source is absent).
- `SchemaError` — invalid or unclaimed schema, unfrozen `ConfigHandle` schema, or CLI/alias binding errors (`AmbiguousBindingError`, `UnknownBindTargetError`, `IntermediateBindTargetError`).
- `MissingConfigError` — every validation failure was a missing required field (sibling to `ConfigValidationError`, not a subclass).
- `ConfigValidationError` — type, coercion, extra-field, or cross-field validation failed (carrying `.original` when safe to expose without leaking secrets).
- `UnboundConfigError` — an unbound `LazyConfig` proxy was dereferenced (inherits from both `ConfiqError` and `AttributeError`).

Both `MissingConfigError` and `ConfigValidationError` carry `contexts: tuple[ErrorContext, ...]` (`field_path`, `sources`, `message`) and forward `.field_path` and `.sources` to the first context.

## Extending `confiq` (Plugins and Custom Adapters)

Custom schema adapters and pluggy hooks live under `confiq.plugins` (`ConfiqSpec`, `SchemaAdapter`, `hookimpl`, `FieldAnnotations`, `FetchedEntry`, `Provenance`, `Plugins`). Pass plugin instances via `plugins=(MyPlugin(),)` on `ResolutionSpec`, `load()`, `explain()`, or `LazyConfig`.
