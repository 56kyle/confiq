# confiq — Implementation Plan and Status

## Current State

`confiq` is implemented through **Stage 10a**, plus the architectural hardening, core testing
ergonomics, API-clarity, usability overhaul, and naming passes (ADRs `0055`–`0068`) and a repository-wide
code-quality pass.

- **Specification:** [`design.md`](design.md)
- **ADRs:** [`decisions/`](decisions/) (`0001`–`0068`)
- **Branch:** `develop`
- **Verification baseline:** `pytest --cov=confiq` (branch+statement coverage passing `.coveragerc` `fail_under = 90`), `ruff check src tests` (0 errors), `nox -s typecheck-3.10` / `typecheck-3.14` (0 errors, 0 warnings), and clean Sphinx docs build (`-E -W`, 0 warnings).

### Core Architectural Invariants

- The `SchemaAdapter.field_annotations()` **path table** (ADR `0026`, `0068`) is the shared key space for provenance, env/CLI binding, custom parsers, secret detection, and validation error paths.
- `ResolutionSpec` (ADR `0017`) is the shared input bundle for `load()`, `load_async()`, `explain()`, `explain_async()`, `ConfigHandle`, and `LazyConfig`.
- The resolver (`_resolve.py`) is **color-agnostic except at the fetch step** (ADR `0035`): `load_async()` and `explain_async()` are thin shells over the same `_resolve_from_fetched()` pipeline as sync `load()` and `explain()`.

## Completed Stages

### Stage 1 — Merge core and error taxonomy — DONE

- `_merge.py`: deep merge with list replacement, per-leaf provenance, and shadowed override trails (`_MergeState`, `ResolvedSnapshot`). `MergeMode.FILL` and source `mode` were removed at the gate (ADR `0036`, `0037`).
- `exceptions.py`: `ConfiqError`, `SourceError`, `SourceNotFoundError`, `SchemaError` hierarchy, and multi-context `MissingConfigError` / `ConfigValidationError` with `ErrorContext` forwarding (ADR `0025`, `0029`, `0040`, `0041`).

### Stage 2 — Schema adapters and path table — DONE

- `adapter/`: `_pydantic.py`, `_dataclass.py`, `_typeddict.py`, `_schemaless.py` (ADR `0038`, `0062`), cycle-safe `_path_table.py`, and covariant `SchemaAdapter` protocol (`_schema_adapter.py`).
- `_hookspecs.py`: `pluggy` adapter dispatch with built-ins first and user plugins winning via LIFO (ADR `0030`, `0062`).

### Stage 3 — Core sync sources and loaders — DONE

- `loader/`: `_json.py` (core), `_toml.py` (`[toml]`), `_yaml.py` (`[yaml]`), and suffix dispatch in `_registry.py` (ADR `0042`).
- `source/`: `_memory.py`, `_env.py`, `_file.py`, `_dotenv.py` (`[dotenv]`), and `_env_mapping.py` (aliases validated resolver-side per ADR `0048`). Structural `Source` / `SyncSource` / `AsyncSource` / `BindingSource` / `AliasedSource` protocols in `_source.py` (vestigial `BaseSource` removed).

### Stage 4 — Color-agnostic resolver pipeline — DONE

- `_resolve.py`: profile filtering, alias validation, binding, merge, custom parser application (ADR `0045`), Pydantic validation, and retained `ResolvedSnapshot` seam (ADR `0043`).

### Stage 5 — Public sync API and test primitives — DONE

- `_load.py`: `ResolutionSpec` (`schemaless()`, `with_overrides()`, `with_sources()`, `load()`, `load_async()`, `explain()`, `explain_async()`) and convenience `load()` / `load_async()` / `explain()` / `explain_async()` entry points (ADR `0046`, `0059`, `0060`, `0061`, `0062`).
- `_schemaless.py`: read-only `SchemalessConfig`.
- Per-handle scoped overrides (`LazyConfig.override()`) replaced the earlier module-level `context.py` in ADR `0063`.

### Stage 6 — Async fetch shell — DONE

- `_resolve.py` / `_load.py`: `resolve_async()` and `load_async()` running `AsyncSource`s via unbounded order-preserving `asyncio.gather` and sync sources inline, with no `to_thread` bridge (ADR `0013`, `0047`).

### Stage 7 — CLI integration — DONE

- `_cli.py`: `ConfigBind` marker (ADR `0027`).
- `source/_argparse.py` (core), `_click.py` (`[click]`), `_typer.py` (`[typer]`), sharing private `_command_context.py` snapshot extraction.
- Eager `Context` snapshotting (ADR `0032`), vendored `typer._click` acquisition with pre-0.26 `click.globals` fallback (ADR `0054`), and full Click/Typer decoupling with `options_from()` retired (ADR `0058`).

### Stage 8 — Live reload and lazy proxy (`[reload]`) — DONE

- `_locks.py`: `ReentrancyGuard`.
- `_handle.py`: `ConfigHandle` with sync `reload()`, async `reload_async()` (ADR `0050`, `0051`), `ConfigHandle.create_async()`, and recursive frozen-schema validation (ADR `0057`).
- `_lazy.py`: `LazyConfig` with atomic frozen `_BoundState` and override-aware validated snapshots (ADR `0031`).

### Stage 9 — Remote `FileSource` via `fsspec` (`[remote]`, `[s3]`, `[gcs]`, `[adl]`) — DONE

- `source/_file.py`: remote URI detection and suffix parsing at construction, `storage_options`, proactive scheme-to-extra `import_optional` hints, and fsspec error mapping tested against `memory://` (ADR `0052`).

### Stage 10a — AWS Secrets Manager (`[aws]`) — DONE

- `source/_aws.py`: `AwsSecretsManagerSource` reading structured secrets via `Loader`, tested in-process with `moto` (ADR `0053`).

### Post-Stage-10a Architectural Hardening and Cleanup — DONE

- **Native Pydantic secrets (ADR `0055`):** retired `ConfigField.secret` and `SecretMaskingError`; auto-detects `SecretStr`, `SecretBytes`, and `Secret[T]` to redact validation/parser failures and mask `explain()` output.
- **Resolution observability (ADR `0056`):** added `explain()`, `explain_async()`, `Explanation[T]`, and `FieldOrigin` with shadowed override trails.
- **Handle async construction and recursive frozen check (ADR `0057`):** added `ConfigHandle.create_async()` and recursive nested-schema frozenness enforcement.
- **CLI decoupling (ADR `0058`):** decoupled `ClickSource` and `TyperSource` over `_command_context.py` and retired `options_from()`.
- **Core testing ergonomics and spec execution methods (ADR `0059`, `0060`, `0061`):** added `ResolutionSpec.with_sources()` / `with_overrides()` and spec execution methods (`spec.load()`, `spec.explain()`, …), split `LazyConfig(schema, sources)` and `LazyConfig.from_spec(spec)` with `bind(*extra_sources)` / `bind_spec()` / `bind_value()` / `bound_to()`, added thread-safe `MutableMemorySource`, and deferred `pytest-confiq`.
- **First-class `SchemalessConfig` schema type (ADR `0062`):** retired `schema=None` so every schema maps `type[T] -> T`, removing all `@overload`s package-wide (22 → 0) and all `cast(...)` calls in `_load.py` (5 → 0).
- **Usability overhaul (ADRs `0063`, `0064`):** moved scoped overrides onto per-handle `LazyConfig.override()` (sync+async, stacked nesting, retiring `confiq.context`), switched `ConfigHandle.on_reload()` to strong references by default (`weak=False` with opt-in `weak=True`), added `DotenvSource(prefix=..., delimiter=...)` parity and trailing-delimiter warnings on `EnvSource`/`DotenvSource`, added top-level dotted shorthand to `with_overrides()` and `override()`, added swapped-alias and missing-attribute/`dict`-schema remediation hints, promoted `Source`/`SyncSource`/`AsyncSource` into `confiq`, moved plugin authoring types into `confiq.plugins`, and overhauled docstrings, README, usage, and API reference docs.
- **Code-quality, public API naming, and test-suite cleanup:** unified schema traversal with cycle protection, refactored `_MergeState` / `_BoundState` / `_resolve.py` / `FileSource`, renamed `PluginList` → `Plugins`, removed `BaseSource`, renamed `ConfigHandle.on_reload(subscriber)`, cleared all Ruff warnings, consolidated duplicated test schemas/doubles into `tests/helpers.py`, and dogfooded `MutableMemorySource` across `test_handle.py`.

## Remaining Work

### Stage 11 — `pytest-confiq` companion plugin (DEFERRED, ADR `0059`)

- Deferred indefinitely until real-world application usage demonstrates repeated pytest-specific boilerplate that core primitives (`LazyConfig.bound_to()`, `MutableMemorySource`, `ResolutionSpec.with_overrides()`, `ResolutionSpec.with_sources()`) do not cleanly cover.

### Stage 10b+ — Additional Cloud Secret/Parameter Sources (DEFERRED)

Deferred until core and `pytest-confiq` settle; each backend requires real or local-dev-server integration testing rather than hand-written boundary fakes:

- **AWS Parameter Store** (`_aws.py`, flat source via `get_parameters_by_path` + `flat_to_nested` / `aliases`, testable with `moto`).
- **Consul KV** (`[consul]`) and **HashiCorp Vault KV** (`[vault]`) — flat sources tested against local `consul agent -dev` / `vault server -dev` subprocesses.
- **GCP Secret Manager** (`[gcp]`) and **Azure Key Vault** (`[azure]`) — gated live-integration tests (no local emulator exists).

### Pre-Release Polish (MOSTLY DONE)

- **Done:** resolved all `nox -s typecheck-3.10` warnings (`0 errors, 0 warnings`), added targeted branch coverage tests (98.26% total coverage, passing `.coveragerc` `fail_under = 90`), removed unused `sphinxcontrib.typer`, and verified a clean `-E -W` Sphinx build with 0 warnings.
- **Remaining:** author user-owned acceptance tests under `tests/acceptance_tests/`.

## Standing Verification Workflow

- **Tests:** `uv run pytest tests/unit_tests tests/integration_tests --no-cov`
- **Lint:** `uv run ruff check src tests`
- **Typecheck:** `uv run basedpyright`
- **Review:** run `python-reviewer` on non-trivial changes before committing.
- **Acceptance tests:** `tests/acceptance_tests/` stays user-owned.
