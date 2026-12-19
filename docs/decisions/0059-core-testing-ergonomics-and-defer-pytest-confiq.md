---
status: accepted
date: 2026-12-18
amends: "0016, 0017, 0019"
---

# Improve Core Testing Ergonomics (`LazyConfig`, `ResolutionSpec.with_sources`, `MutableMemorySource`) and Defer `pytest-confiq`

## Context and Problem Statement

Now that `confiq`'s core API has solidified (through Stage 10a and ADRs `0055`–`0058`), revisiting
[ADR 0016](0016-pytest-confiq-testing-plugin.md) (`pytest-confiq`) against concrete user-application
tests exposed two opposite findings:

1. **Most of the original `pytest-confiq` design fights `confiq`'s ethos or duplicates plain Python:**
   - An unconditional autouse fixture wiping `os.environ` and changing `cwd` breaks unrelated tests
     and OS-critical environment variables (`PATH`, `SYSTEMROOT`, `TEMP`, `SSL_CERT_FILE`,
     `VIRTUAL_ENV`), and contradicts confiq's explicitness principle.
   - A generic plugin-supplied `config` fixture cannot know the application's schema type, so it is
     statically typed as `Any` — strictly worse than constructing `Settings(...)` or calling
     `load(spec_with(spec, {...}))`.
   - Custom pytest markers over `spec_with()` add indirection without beating standard
     `@pytest.mark.parametrize` paired with `spec_with()`.
2. **Every remaining testing pain point turned out to be a missing core primitive, not a pytest
   plugin gap** (fulfilling ADR 0016's own rule: *"if the core primitives are not ergonomic enough
   for the plugin to stay thin, that is a signal to improve the core"*):
   - **`LazyConfig` forced boilerplate and mocking.** `LazyConfig.__init__` required a
     `spec_builder: Callable[..., ResolutionSpec[T]]` callback (forcing every app to write an
     `if cli is not None: sources.append(cli)` wrapper) and exposed only `bind(cli=...)`. Because
     `bind()` always ran production sources (such as `/etc/myapp/config.toml` or
     `AwsSecretsManagerSource`) and `context.override()` refused unbound handles, unit testing
     `LazyConfig`-reading code forced users to mock production sources or patch private attributes.
   - **Extending a shared `ResolutionSpec` with a runtime source required manual list rebuilding.**
     `spec_with(spec, overrides)` spliced a `MemorySource`, but appending a runtime `TyperSource()`
     or `ClickSource()` still required a custom `build_spec()` helper.
   - **Testing `ConfigHandle.reload()` without touching disk required hand-rolling a mutable
     source.** `MemorySource` is intentionally immutable, so testing reload transitions forced
     every test suite to write its own mutable fake source or write temp files to disk.

## Decision Drivers

- **Zero mocking for unit tests.** Users should never need to mock production sources or monkeypatch
  internals just to test code that reads `LazyConfig` or reacts to `ConfigHandle.reload()`.
- **Explicit over magic.** Keep testing explicit, type-safe, and free of silent global autouse
  hooks.
- **No `build_spec` ceremony for the 95% case.** Declaring static sources once and supplying
  invocation-time CLI sources at `bind()` / `load()` time should require no wrapper function.
- **Preserve ADR 0032 eager CLI snapshotting.** `ClickSource()` and `TyperSource()` continue to
  snapshot eagerly inside the active command invocation; they are passed at `bind()` or
  `spec.with_sources()` time, not imported into module-level static source lists.
- **No breadth for its own sake (`design.md` §15).** Do not ship a separate `pytest-confiq`
  distribution until real-world application usage reveals repeated pytest-specific boilerplate that
  cannot be served better by core primitives.

## Considered Options

### `LazyConfig` construction and test seam

- **Option A (chosen): `LazyConfig` accepts a `ResolutionSpec[T]` or `(schema, sources, *, profile,
  plugins)` directly (mirroring `load()`), plus `bind(*extra_sources)`, `bind_spec(spec)`,
  `bind_value(value)`, and `bound_to(target)` context manager.** Eliminates `build_spec` for the
  95% case, keeps `bind_spec()` for custom dynamic source ordering, and lets tests bind a real
  `Settings(...)` value (or test `ResolutionSpec`) with guaranteed restoration on exit — zero
  mocking, works cleanly with `context.override(...)`, and knows `spec.schema` / `spec.plugins`
  upfront (supporting Pydantic models, dataclasses, and plugin adapters over Pydantic-serializable
  schemas while refusing schemaless and `TypedDict` schemas upfront).
- **Option B: Keep `spec_builder` callable only and add `bind_value` / `bound_to`.** Rejected:
  leaves every user writing `def build_spec(*, cli=None)` boilerplate and still lacks upfront
  `schema`/`plugins` metadata when unbound.
- **Option C: Allow `context.override()` on an unbound `LazyConfig` without binding.** Rejected:
  masks accidental unbound reads in tests and fails when a partial override omits required fields
  that belong to a test base.

### Extending a `ResolutionSpec` with runtime sources

- **Option A (chosen): Add `ResolutionSpec.with_sources(*extra_sources: Source) -> ResolutionSpec[T]`
  returning a new frozen spec with *extra_sources* appended at highest precedence.** `spec_with()`
  delegates to `spec.with_sources(MemorySource(...))`.
- **Option B: Rely on `dataclasses.replace(spec, sources=(*spec.sources, cli))`.** Rejected:
  verbose and exposes tuple concatenation mechanics at every CLI command call site.

### Mutable in-process source

- **Option A (chosen): Add `MutableMemorySource` in `confiq.source` (re-exported from `confiq`),
  keeping `MemorySource` strictly immutable.** Provides `replace(data)` (full swap), `update(data)`
  (deep-merge using `confiq`'s own `merge_sources`), and `clear()`, guarded by a `threading.Lock`
  with deep copies on every write and `fetch()`.
- **Option B: Make `MemorySource` mutable.** Rejected: breaks the defensive immutability guarantee
  that keeps `ResolutionSpec` snapshots safe from accidental external mutation.
- **Option C: Put `MutableMemorySource` only in a separate `pytest-confiq` package.** Rejected:
  dynamic in-process config overrides feeding `ConfigHandle` have legitimate non-test uses too, and
  shipping it in core keeps zero-mocking reload testing available with zero extra packages.

### `pytest-confiq` companion plugin

- **Option A (chosen): Defer `pytest-confiq` indefinitely (Stage 11 retired from the v0.1 build
  plan).** Revisit only if real-world application usage surfaces repeated pytest-specific
  boilerplate that core primitives cannot cleanly cover.
- **Option B: Ship a minimal `pytest-confiq` package now (`config_sandbox` + `confiq_bind`).**
  Rejected: with `LazyConfig.bound_to()` and `MutableMemorySource` in core, the remaining surface
  is thin sugar over `tmp_path` + `monkeypatch` that does not yet justify maintaining a second
  distribution.

## Decision Outcome

1. **`ResolutionSpec.with_sources(*extra_sources: Source) -> ResolutionSpec[T]`** (`_load.py`):
   returns `self` when no sources are passed, else a new frozen `ResolutionSpec[T]` with
   `extra_sources` appended at highest precedence.
2. **Simplified `LazyConfig[T]`** (`_lazy.py`):
   - Constructor overloads accept `LazyConfig(spec)` or `LazyConfig(schema, sources, *, profile=None,
     plugins=())`, refusing `schema=None` and `TypedDict` upfront with `SchemaError` (the
     attribute-forwarding proxy requires an attribute-based schema).
   - `bind(*extra_sources: SyncCapable) -> None` resolves `self._spec.with_sources(*extra_sources)`.
   - `bind_spec(spec: ResolutionSpec[T]) -> None` resolves an explicit one-off spec (e.g. dynamic
     source ordering or a test spec), verifying `spec.schema is self._schema`.
   - `bind_value(value: T) -> None` checks `isinstance(value, self._schema)` and binds directly to
     an already-constructed `T` instance using `self._spec.schema` and `self._spec.plugins` with
     zero I/O, preserving full `context.override()` validation and secret-redaction support.
   - `bound_to(target: T | ResolutionSpec[T])` context manager binds to a value or spec for the
     scope of the `with` block and restores the prior bound state (including unbound or an outer
     `bound_to`) on exit.
3. **`MutableMemorySource`** (`source/_memory.py`, exported from `confiq.source` and `confiq`):
   thread-safe mutable `SyncSource` with `replace(data)`, deep-merging `update(data)`, `clear()`,
   and deep-copy isolation on reads and writes.
4. **Defer `pytest-confiq`:** amend ADR 0016 and `design.md` §11 to reflect that core testing
   ergonomics cover the primary testing workflows without requiring a companion pytest plugin.

## Consequences

**Positive:**
- Zero `build_spec(*, cli=None)` boilerplate for both `LazyConfig` and shared `ResolutionSpec`
  callers.
- Zero mocking required to unit test `LazyConfig`-reading code or `ConfigHandle` reload handlers.
- One fewer package and zero pytest-plugin maintenance burden pre-1.0.
- `LazyConfig` now validates schema support (`BaseModel`/dataclass) upfront and enforces matching
  schemas on `bind_spec()` and `bind_value()`.

**Negative:**
- Breaking change to `LazyConfig.__init__` (replaces `spec_builder` callable with `ResolutionSpec`
  or `(schema, sources)`) and `LazyConfig.bind(cli=...)` → `LazyConfig.bind(*extra_sources)`.
  Acceptable pre-1.0 with no external users.
- Users writing end-to-end CLI/file/env tests that want isolated `cwd` and prefix-scrubbed
  `os.environ` use pytest's built-in `tmp_path` and `monkeypatch` directly (until/unless real usage
  motivates a companion plugin later).
