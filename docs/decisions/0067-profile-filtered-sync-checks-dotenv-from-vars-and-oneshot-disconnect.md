---
status: accepted
date: 2026-12-30
amends: "0013, 0051, 0063, 0066"
---

# Profile-Filtered Sync Checks, `DotenvSource.from_vars()`, and One-Shot Disconnect Handles

## Context and Problem Statement

The comparative cold-user study on `48a8afe` surfaced three edge-case bugs in sync/reload handling and one flat-source parity gap:

1. **Profile-excluded `AsyncSource`s blocked synchronous entry points.** `require_sync_sources()` inspected the full `sources` sequence *before* `_filter_by_profile()` dropped non-matching profile sources. Putting an `AsyncSource(..., profile="dev")` into a shared `ResolutionSpec` caused sync `spec.load()`, `spec.explain()`, `ConfigHandle(spec)`, `handle.reload()`, and `LazyConfig.bind_spec()` to raise `AsyncRequiredError` even when `profile="prod"` or `profile=None` excluded that source before fetching.
2. **Stale `disconnect()` handles could unsubscribe later re-registrations and retain references.** In `ConfigHandle.on_reload()`, the strong-reference disconnect callback (`lambda: signal.disconnect(subscriber)`) was neither one-shot nor reference-clearing. Calling `d1 = handle.on_reload(sub); d1(); d2 = handle.on_reload(sub); d1()` unsubscribed `d2`, and holding onto a spent disconnect handle retained strong references to both `subscriber` and Blinker's `Signal`.
3. **Misleading error message when a sync wrapper returned an awaitable under sync `reload()`.** Unlike `async def` subscribers (which are rejected *before* swapping `handle.current`), a sync `lambda` returning a coroutine cannot be detected until it executes *after* the snapshot swap. Reusing `_ASYNC_SUBSCRIBER_MESSAGE` (`"reload() cannot run..."`) falsely implied that the reload had not swapped `handle.current`.
4. **Missing `from_vars()` parity on `DotenvSource`.** ADR 0066 added `EnvSource.from_vars(*names)` and `DotenvSource(prefix=None, aliases=...)`, leaving shared `.env` users under `extra="forbid"` to repeat `{name.lower(): name}` mappings manually.

## Decision Drivers

- **Consistent profile semantics across sync and async paths.** A profile-excluded source does not participate in resolution and must not force callers onto async entry points, while non-`Source` inputs and invalid `profile` arguments must still fail upfront with `TypeError`.
- **Honest failure reporting.** Error messages must reflect actual state transitions — specifically distinguishing pre-swap async-subscriber refusal from post-swap returned-awaitable refusal.
- **Safe, leak-free disconnect handles.** Calling a spent `disconnect()` handle again must be a no-op that never disturbs later re-registrations and releases its captured references to both the subscriber and Blinker signal.
- **Safe argument ordering on `DotenvSource.from_vars()`.** Variable names should come positionally (`*names`), with `path=".env"` keyword-only so `DotenvSource.from_vars("DATABASE_URL", "PORT")` can never silently misinterpret `"DATABASE_URL"` as a `.env` file path.

## Considered Options

### Profile-filtered sync validation

- **Option A:** Keep checking all sources in `require_sync_sources()` regardless of `profile`. Rejected: contradicts ADR 0015's contract that non-matching profile sources are dropped before fetching and prevents sharing one multi-profile spec across sync prod and async dev workflows.
- **Option B (chosen):** Accept `profile: str | None = None` in `require_sync_sources()`, validate every entry via `require_source_sequence()` upfront, then filter via `_filter_by_profile(validated, profile)` before rejecting participating `AsyncSource` or unfetchable entries. Validate `profile` via `_require_profile(profile)` before `require_sync_sources()` in `load()` / `explain()`.

### `DotenvSource.from_vars()` parameter ordering

- **Option A:** Positional `path` first (`DotenvSource.from_vars(path, *names)`). Rejected: a caller mirroring `EnvSource.from_vars("DATABASE_URL", "PORT")` would silently treat `"DATABASE_URL"` as the file path with `required=False`, returning `{}` without error.
- **Option B (chosen):** Positional `*names: str` with keyword-only `path: str | Path = ".env"` (sharing `derive_var_aliases()` in `confiq.source._env_mapping` with `EnvSource.from_vars()`). Mirrors `EnvSource.from_vars()` directly, defaults to `".env"`, and eliminates silent path/name confusion.

### One-shot disconnect handles

- **Option A:** Keep plain `lambda: signal.disconnect(subscriber)`. Rejected: stale calls unsubscribe re-registered subscribers and leak references.
- **Option B (chosen):** Build dedicated one-shot closures (`_make_strong_disconnect`, `_make_weak_disconnect`) that clear both their `signal` and subscriber/weakref captures on first invocation. Repeat calls are no-ops; Blinker's identity-based set semantics remain unchanged for active registrations.

## Decision Outcome

1. **Profile-aware `require_sync_sources()` (`src/confiq/_resolve.py`, `_load.py`, `_handle.py`, `_lazy.py`):**
   - Added `profile: str | None = None` to `require_sync_sources()`, running `require_source_sequence()` on all entries first and `_filter_by_profile()` before sync-capability checks.
   - Threaded `profile` from `ResolutionSpec.load()`, `ResolutionSpec.explain()`, `load()`, `explain()`, `ConfigHandle.__init__()`, `ConfigHandle.reload()`, and `LazyConfig.bind_spec()`.
   - Added upfront `_require_profile(profile)` in `load()` and `explain()` before `require_sync_sources()`.
2. **One-shot reference-releasing disconnect handles and honest post-swap awaitable wording (`src/confiq/_handle.py`):**
   - Added `_SYNC_RETURNED_AWAITABLE_MESSAGE` explicitly noting that the subscriber returned an awaitable *after* the snapshot swapped.
   - Replaced strong disconnect lambda with `_make_strong_disconnect()` and updated `_make_weak_disconnect()` so both are one-shot and clear captured `signal` and subscriber/weakref references on disconnect.
3. **Shared `derive_var_aliases()` and `DotenvSource.from_vars()` (`src/confiq/source/_env_mapping.py`, `_env.py`, `_dotenv.py`):**
   - Extracted `derive_var_aliases(names, *, delimiter)` into `_env_mapping.py` (with upfront `validate_delimiter(delimiter)`), shared by `EnvSource.from_vars()` and `DotenvSource.from_vars()`.
   - Added `DotenvSource.from_vars(*names, path=".env", delimiter="__", aliases=None, required=False, profile=None)` and upfront `isinstance(path, (str, Path))` validation in `DotenvSource.__init__()`.

## Consequences

**Positive:**
- Multi-profile `ResolutionSpec`s containing a profile-scoped `AsyncSource` work synchronously under non-matching profiles without forcing `load_async()` or `ConfigHandle.create_async()`.
- Spent `disconnect()` handles cannot accidentally unsubscribe re-registered subscribers or retain strong references to subscribers or signals.
- `DotenvSource.from_vars()` eliminates repetitive `{var.lower(): var}` alias dicts for shared `.env` files while remaining safe under `extra="forbid"` and avoiding positional path/name footguns.

**Negative:**
- Static callers holding mixed `Sequence[Source]` lists with profile-scoped `AsyncSource`s still pass them via `ResolutionSpec(...).load()` / `spec.explain()` / `ConfigHandle(spec)` / `LazyConfig.from_spec(spec)` rather than `load()` / `explain()`, which intentionally preserve `Sequence[SyncCapableSource]` statically so accidental async-source calls remain static type errors.
