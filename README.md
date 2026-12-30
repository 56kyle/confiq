# confiq

Typed Python configuration computed from an explicit, ordered list of sources.

`confiq` reconciles application configuration, CLI arguments, and tests around one model:

- **One declaration point:** field defaults live in the schema (Pydantic `BaseModel`, dataclass, or `TypedDict`).
- **Explicit precedence:** sources merge in list order from lowest to highest; later entries win.
- **Consumer-only CLI integration:** `ArgparseSource`, `ClickSource`, and `TyperSource` read only arguments the user explicitly set.
- **Visible origin:** validation errors report the winning source per field, and `explain()` shows each leaf's winning source and shadowed source trail.
- **Value-first lifecycle:** `load()` returns a plain typed value; live reload (`ConfigHandle`) and ambient access (`LazyConfig`) are opt-in.

---

**[Documentation](https://confiq.readthedocs.io/)** | **[Design Specification][design specification]** | **[ADRs][adrs]** | **[Issue Tracker](https://github.com/56kyle/confiq/issues)**

---

## Installation

Install the core package (depends only on `pydantic`, `pluggy`, and `typing-extensions`):

```bash
pip install confiq
```

Install optional extras only for the integrations you use:

| Extra                        | Adds                                                                 |
| ---------------------------- | -------------------------------------------------------------------- |
| `yaml`, `toml`, `common`     | YAML loader and Python 3.10 TOML backport (`tomllib` is built in on 3.11+) |
| `dotenv`                     | `DotenvSource` (`python-dotenv`)                                     |
| `click`, `typer`, `cli`      | `ClickSource` / `TyperSource` (`cli` installs both)                  |
| `reload`                     | `ConfigHandle` live reload (`blinker`)                               |
| `remote`, `s3`, `gcs`, `adl` | Remote `FileSource` via `fsspec` and cloud filesystem backends       |
| `aws`                        | `AwsSecretsManagerSource` (`boto3`)                                  |
| `all`                        | All optional extras                                                  |

Example:

```bash
pip install "confiq[common,cli,reload]"
```

## Quickstart

### Load a typed configuration

List sources from **lowest to highest precedence**. Later entries override earlier entries at each leaf field. `EnvSource("APP")` appends `"__"` automatically, so `APP__DATABASE__HOST` maps to `database.host` (do not include a trailing underscore in `prefix`).

```python
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, SecretStr

from confiq import EnvSource, FileSource, load


class Database(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    host: str = "localhost"
    port: int = 5432
    password: SecretStr


class Settings(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    database: Database
    debug: bool = False


settings = load(
    Settings,
    sources=[
        FileSource("config.toml", required=False),  # lowest precedence
        EnvSource("APP"),                           # highest precedence (matches APP__DATABASE__HOST)
    ],
)
```

### Explain where each value came from

Use `explain()` (or `explain_async()`) to inspect the validated config alongside each leaf's winning source and shadowed source names (`FieldOrigin.shadowed` records overridden source names, not prior values). Pydantic `SecretStr`, `SecretBytes`, and `Secret[T]` fields are masked automatically.

```python
from confiq import explain

result = explain(Settings, sources=[FileSource("config.toml"), EnvSource("APP")])
print(result)
settings = result.value
```

### Live reload and async loading

Use `load_async()` when your source list contains an `AsyncSource`. For runtime reload, wrap a `ResolutionSpec` in `ConfigHandle` (`confiq[reload]`), read the active snapshot via `handle.current`, and subscribe to updates with `handle.on_reload()`:

```python
from confiq import ConfigHandle, EnvSource, FileSource, ResolutionSpec

spec = ResolutionSpec(Settings, sources=[FileSource("config.toml"), EnvSource("APP")])
handle = ConfigHandle(spec)
print(handle.current.database.host)

disconnect = handle.on_reload(lambda old, new: print(f"debug: {old.debug} -> {new.debug}"))
updated = handle.reload()
disconnect()
```

For specs that contain async sources or run inside an event loop, create the handle with `await ConfigHandle.create_async(spec)` and reload with `await handle.reload_async()`.

See the [usage guide] for schemas, CLI sources, custom parsers, custom sources, `LazyConfig`, and schemaless access, or the [design specification] for the full architecture.

## Development Setup

1. Clone the repository:
   ```bash
   git clone https://github.com/56kyle/confiq.git
   cd confiq
   ```
2. Install dependencies with `uv`:
   ```bash
   uv sync
   ```
3. Run the verification checks:
   ```bash
   uv run pytest tests/unit_tests tests/integration_tests --no-cov
   uv run ruff check src tests
   uv run basedpyright
   ```
4. List available Nox tasks:
   ```bash
   uvx nox -l
   ```

## Documentation and Project Status

- [Design Specification][design specification] — full architecture, contracts, and non-goals
- [Implementation Plan][implementation plan] — completed stages and remaining roadmap
- [Architecture Decision Records][adrs] — rationale for design decisions (`0001`–`0066`)
- [Usage Guide][usage guide] — practical overview of the public API

## Contributing

Report bugs or propose changes on the [issue tracker](https://github.com/56kyle/confiq/issues). Read the [contributor guide] and [code of conduct] before opening a pull request.

## License

Distributed under the MIT license. See the [license] for details.

<!-- github-links -->

[design specification]: docs/design.md
[implementation plan]: docs/implementation_plan.md
[adrs]: docs/decisions/
[usage guide]: docs/usage.md
[contributor guide]: CONTRIBUTING.md
[code of conduct]: CODE_OF_CONDUCT.md
[license]: LICENSE
