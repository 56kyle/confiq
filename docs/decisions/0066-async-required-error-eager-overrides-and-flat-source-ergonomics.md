---
status: accepted
date: 2026-12-30
amends: "0048, 0051, 0063, 0064, 0065"
---

# Unify Sync-on-Async Rejections (`AsyncRequiredError`), Validate Bound Overrides Eagerly, and Align Flat-Source Ergonomics

## Context and Problem Statement

The v0.5.0 cold-user usability retest surfaced five smaller ergonomic and contract asymmetries across reload handling, `LazyConfig.override()`, and flat-namespace sources:

1. **Inconsistent exceptions for sync-on-async rejection.** Calling sync `load()`, `explain()`, `ConfigHandle(spec)`, `LazyConfig.bind()`, or `handle.reload()` with an `AsyncSource` raised base `ConfiqError`, whereas calling sync `handle.reload()` with a registered async subscriber raised `RuntimeError`. Meanwhile, async callable edge cases (`functools.partialmethod`, delegated callable `__call__`, and sync lambdas returning coroutines) could bypass async detection or emit unawaited-coroutine warnings.
2. **Silent invalid overrides when `config` is not dereferenced.** `LazyConfig.override()` previously validated overlaid data lazily on first attribute read. In tests where the code under test returned early without touching `config`, an invalid override silently passed.
3. **Clearing free-form mapping fields in `override()`.** Because `override()` deep-merges mappings (§6.3), `override({"labels": {}})` is a no-op rather than emptying `labels`, raising the question of whether to add a replacement sentinel (`Replace(...)`) or keep uniform deep-merge semantics.
4. **Asymmetry on `DotenvSource(prefix=None)`.** Both `EnvSource` and `SecretDirSource` supported `prefix=None` with explicit `aliases` (aliases-only selection), whereas `DotenvSource` rejected `prefix=None` with `TypeError`, blocking selective reads from shared `.env` files under `extra="forbid"`.
5. **Repetitive `aliases` maps for unprefixed 12-factor `EnvSource`.** After ADR 0065 forbade `EnvSource("")`, unprefixed 12-factor apps had to repeat each name (`{"database_url": "DATABASE_URL", "port": "PORT", ...}`) even when every variable name already followed standard casing and delimiter rules.

## Decision Drivers

- **Symmetric, catchable error taxonomy.** Every "you called a sync entry point on an async source or subscriber" failure should raise one dedicated `ConfiqError` subclass, distinct from concurrent/re-entrant reload `RuntimeError`.
- **Fail fast in tests without breaking pre-bound override wrapping.** Invalid overrides on an already-bound `LazyConfig` should fail immediately on block entry, while still letting `override()` wrap outside `bound_to()`.
- **Keep merge rules uniform and schema-blind.** Avoid adding replacement sentinel types to `_merge.py` when `bound_to()` already handles wholesale value replacement cleanly.
- **Keep `EnvSource` safe from ambient `os.environ` scans.** Unprefixed convenience must remain 100% explicit per variable name with full `AliasedSource` schema validation.

## Considered Options

### Sync-on-async rejection exception

- **Option A:** Keep `ConfiqError` for async sources and `RuntimeError` for async subscribers. Preserves existing behavior, but leaves an unnecessary exception asymmetry.
- **Option B:** Raise base `ConfiqError` for both. Removes the asymmetry, but prevents callers from catching sync-on-async mismatches specifically without catching unrelated `ConfiqError` subclasses.
- **Option C (chosen):** Add `AsyncRequiredError(ConfiqError)` and raise it for every sync-on-async rejection (async sources and async subscribers/returned awaitables), keeping `RuntimeError` solely for concurrent/re-entrant reloads (`ReentrancyGuard`).

### `LazyConfig.override()` validation timing and dict clearing

- **Validation timing — Option A:** Keep purely lazy validation on first read. Leaves invalid overrides undetected when a test exits before reading `config`.
- **Validation timing — Option B (chosen):** Validate and memoize eagerly in `OverrideScope.__enter__()` whenever the handle is already bound (before installing the `ContextVar` token so failed entries leave state untouched); keep deferred validation when entered while unbound so `override()` can still wrap outside `bound_to()`.
- **Dict clearing — Option A (chosen):** Keep uniform deep-merge semantics and document using `bound_to()` to replace a mapping wholesale.
- **Dict clearing — Option B:** Add a `Replace(...)` sentinel wrapper to `_merge.py`. Rejected: introduces public sentinel surface and special cases across merge, dotted expansion, nested overrides, and `explain()` for a narrow case already covered by `bound_to()`.

### Flat-source parity and `EnvSource.from_vars()`

- **DotenvSource — Option A (chosen):** Accept `prefix: str | None = ""` on `DotenvSource` (matching `SecretDirSource`), rejecting `prefix=None` without `aliases` with `ValueError`.
- **DotenvSource — Option B:** Keep `prefix: str = ""` only. Rejected: breaks parity across the three flat sources and prevents selective reads from shared `.env` files.
- **EnvSource 12-factor convenience — Option A:** Keep only `EnvSource(aliases=...)`. Safe, but repetitive when names already match config paths.
- **EnvSource 12-factor convenience — Option B (chosen):** Add `EnvSource.from_vars(*names, delimiter="__", aliases=None, profile=None)` deriving `{dotted_path: VAR_NAME}` aliases from explicitly named variables and constructing a standard `EnvSource(prefix=None, ...)`.
- **EnvSource 12-factor convenience — Option C:** Derive aliases automatically from a schema (`aliases_for(Settings)`). Rejected: risks silent hijacking by ambient host variables such as `USER`, `HOME`, or `PATH`.

## Decision Outcome

1. **`AsyncRequiredError(ConfiqError)` (`src/confiq/exceptions.py`, `confiq`, `_resolve.py`, `_handle.py`):**
   - Added and exported `AsyncRequiredError(ConfiqError)`.
   - `require_sync_sources()` raises `AsyncRequiredError` whenever an async-only source is passed to `load()`, `explain()`, `spec.load()`, `spec.explain()`, `ConfigHandle(spec)`, `ConfigHandle.reload()`, `LazyConfig.bind()`, or `LazyConfig.bind_spec()`.
   - `ConfigHandle.reload()` raises `AsyncRequiredError` whenever a live async subscriber is registered or a sync-registered wrapper returns an awaitable (closing any returned coroutine first to avoid `RuntimeWarning`).
   - `ConfigHandle.reload_async()` gathers any awaitables returned by sync-registered wrappers (such as `lambda old, new: async_fn(old, new)`) alongside async subscribers.
   - `_is_async_callable()` unwraps `functools.partial` and `functools.partialmethod` and traverses `type(target).__call__` with cycle protection.
   - Documented Blinker's identity-based set semantics for duplicate `on_reload()` registrations rather than layering custom ref-counting over Blinker weak references.
2. **Eager bound validation on `LazyConfig.override()` (`src/confiq/_lazy.py`):**
   - `OverrideScope.__enter__()` invokes `LazyConfig._validate_override_if_bound(frame)` before setting the `ContextVar` token. Bound handles validate and memoize immediately on entry; unbound handles defer validation until dereference after binding.
   - Kept uniform deep-merge semantics without a replacement sentinel (`bound_to()` replaces a dict wholesale).
3. **`DotenvSource(prefix: str | None = "")` (`src/confiq/source/_dotenv.py`, `_env_mapping.py`):**
   - Changed `DotenvSource.prefix` to `str | None = ""`, rejecting `prefix=None` without `aliases` with `ValueError`, and removed the now-unused `validate_str_prefix()` helper from `_env_mapping.py`.
4. **`EnvSource.from_vars()` (`src/confiq/source/_env.py`):**
   - Added `EnvSource.from_vars(*names, delimiter="__", aliases=None, profile=None)` deriving lowercase dotted paths from explicit variable names, rejecting empty names/segments and duplicate derived paths, allowing `aliases` to override derived entries, and returning a standard aliases-only `EnvSource(prefix=None, ...)`.

## Consequences

**Positive:**
- Every sync-on-async mismatch across loading, explanation, lazy binding, and live reload raises one dedicated `AsyncRequiredError(ConfiqError)`.
- Invalid `LazyConfig.override()` blocks fail immediately at `with handle.override(...):` when bound, with zero redundant validation on subsequent reads inside the block.
- All three flat sources (`EnvSource`, `DotenvSource`, `SecretDirSource`) share uniform `prefix=None` aliases-only support, and `EnvSource.from_vars(...)` removes repetition in unprefixed 12-factor apps without scanning ambient `os.environ`.

**Negative:**
- Breaking pre-1.0 exception type change on `ConfigHandle.reload()` with an async subscriber (`RuntimeError` -> `AsyncRequiredError`), and tests catching `ConfigValidationError` on an already-bound `LazyConfig.override()` must wrap the `with handle.override(...):` statement itself rather than only a read inside its body. Acceptable pre-1.0.
