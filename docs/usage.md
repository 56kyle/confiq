# Usage

`confiq` is a Python library. Applications compute configuration by passing a schema and an ordered list of sources to `load()`, `load_async()`, `explain()`, or `explain_async()`.

For the full specification, see [design.md](design.md). For the generated API reference, see [reference.md](reference.md).

## Schemas

`confiq` validates merged source data into one of four schema shapes:

- **Pydantic `BaseModel`** (or Pydantic `@dataclass`) — full validation, defaults, and automatic masking for `SecretStr`, `SecretBytes`, and `Secret[T]`.
- **Stdlib `@dataclass`** — validated via Pydantic `TypeAdapter`.
- **`TypedDict`** — validated via Pydantic `TypeAdapter` (use `typing_extensions.TypedDict` on Python < 3.12).
- **Schemaless (`SchemalessConfig`)** — returns a read-only `SchemalessConfig` mapping with nested subscript access (or construct specs with `ResolutionSpec.schemaless(...)`).

## Sources and Precedence

Sources are evaluated in list order. Later sources override earlier sources at each leaf path; lists replace rather than concatenate.

Built-in sources:

- `MemorySource(data)` — immutable in-memory mapping for defaults, overrides, and tests.
- `MutableMemorySource(data=None)` — thread-safe mutable in-memory mapping (`replace`, deep-merging `update`, `clear`) for dynamic overrides and `ConfigHandle` reload tests.
- `FileSource(path, *, loader=None, required=True, profile=None, storage_options=None)` — local files via `pathlib` (JSON built in; TOML/YAML via `[toml]`/`[yaml]`) or remote URIs via `fsspec` (`[remote]`, `[s3]`, `[gcs]`, `[adl]`).
- `EnvSource(prefix, delimiter="__", *, aliases=None, profile=None)` — maps `PREFIX__SECTION__FIELD` environment variables to nested paths.
- `DotenvSource(path=".env", *, aliases=None, required=False, profile=None)` — reads `.env` files (`[dotenv]`) with the same nesting and alias rules.
- `AwsSecretsManagerSource(secret_id, ...)` — reads a JSON/structured secret from AWS Secrets Manager (`[aws]`).
- `ArgparseSource`, `ClickSource` (`[click]`), and `TyperSource` (`[typer]`) — capture only CLI arguments the user explicitly supplied.

Every source accepts an optional `profile` tag. When `load(..., profile="prod")` runs, sources tagged with another profile are skipped, while untagged sources (`profile=None`) always run.

## Custom Parsers and Secrets

Attach a custom string parser to a field with `typing.Annotated` and `ConfigField`:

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

Mark sensitive fields using Pydantic's native `SecretStr`, `SecretBytes`, or `Secret[T]` types. `confiq` masks those fields in `explain()` output and redacts their raw values from validation and parser exceptions.

## CLI Integration

CLI sources map explicitly set arguments onto schema leaves by convention (`--database-host` / `database_host` → `database.host`). Use `ConfigBind("dotted.path")` to override the target path, or `ConfigBind(None)` to exclude a flag from configuration.

```python
import click
from pydantic import BaseModel

from confiq import ClickSource, ConfigBind, EnvSource, load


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

`TyperSource` uses the same binding contract and reads from Typer's active context (`typer._click` on Typer >= 0.26, or `click.globals` on older Typer releases), or an explicit `context=...` argument.

## Resolution Specs and Observability

Bundle a schema, source list, profile, and plugins into an immutable `ResolutionSpec` to compose overrides and reuse across `spec.load()`, `spec.explain()`, `ConfigHandle`, and `LazyConfig.from_spec()`:

```python
from confiq import EnvSource, FileSource, ResolutionSpec

spec = ResolutionSpec(
    Settings,
    sources=[FileSource("config.toml", required=False), EnvSource("APP")],
)

settings = spec.load()
report = spec.explain()
print(report)

test_settings = spec.with_overrides({"port": 9000}).load()
```

## Async Loading and Live Reload

- Use `await load_async(...)` / `await spec.load_async()` or `await explain_async(...)` / `await spec.explain_async()` whenever the source list includes an `AsyncSource`. Sync entry points reject async-only sources and point to their async counterparts.
- Use `ConfigHandle(spec)` (or `await ConfigHandle.create_async(spec)`) from `confiq[reload]` for runtime reload. `ConfigHandle` requires a recursively frozen schema (`ConfigDict(frozen=True)` or `@dataclass(frozen=True)` on the root and all nested schema structs).
- Register reload callbacks with `disconnect = handle.on_reload(subscriber)`, where `subscriber(old, new)` receives the previous and new snapshots.

## Ambient Access (`LazyConfig`)

Applications that prefer a module-level `config` name while still binding CLI arguments in an entry point can use `LazyConfig`:

```python
from confiq import ClickSource, EnvSource, FileSource, LazyConfig, context

config_handle = LazyConfig(
    Settings,
    sources=[FileSource("config.toml", required=False), EnvSource("APP")],
)
config = config_handle.value  # proxy typed as Settings

# In the application entry point:
config_handle.bind(ClickSource())

# In tests (zero mocking, restores prior state on exit):
with config_handle.bound_to(Settings(host="test-host", port=8080)):
    with context.override({"port": 9999}):
        assert config.port == 9999
```
