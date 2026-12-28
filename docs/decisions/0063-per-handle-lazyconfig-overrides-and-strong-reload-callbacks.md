---
status: accepted
date: 2026-12-28
amends: "0018, 0019, 0028, 0031, 0051, 0059"
---

# Move Scoped Overrides onto `LazyConfig.override()` and Make `ConfigHandle.on_reload()` Strong by Default

## Context and Problem Statement

A cold first-time user review of `confiq`'s public API exposed two high-severity lifetime and
scoping traps in the opt-in handle surfaces (`LazyConfig` and `ConfigHandle`):

1. **Module-level `confiq.context` overrides collided across handles, split sync/async spelling,
   and replaced rather than stacked on nesting.**
   - ADR `0028` and ADR `0031` placed scoped overrides in a separate `confiq.context` module
     (`override()` and `async_override()`) backed by a single module-level `ContextVar`.
   - Because `load()` intentionally ignores the overlay (ADR `0028`), `LazyConfig` was the sole
     reader of `confiq.context`. Putting the primitive in a separate global module hid which object
     it affected, caused overrides intended for one `LazyConfig` instance to apply to every other
     `LazyConfig` handle in the same process, forced callers to remember separate sync and async
     helper names, and replaced the outer override mapping instead of merging inner over outer when
     blocks nested.
2. **`ConfigHandle.on_reload()` silently dropped lambdas and local closures on GC.**
   - `ConfigHandle.on_reload()` passed callbacks directly to `blinker.Signal.connect()`, whose
     default is `weak=True`.
   - Whenever a caller wrote `handle.on_reload(lambda old, new: ...)` and discarded the returned
     disconnect callable (including in `README.md` or inline startup hooks), garbage collection
     collected the anonymous function immediately and reload notifications silently stopped firing.
   - This silent disappearance violates design principle 4 (refusal over silent degradation) and
     contradicts the everyday expectation of callback registration in Python.

## Decision Drivers

- **Keep override scope attached to the object it modifies.** A user who owns `config_handle`
  should see `config_handle.override(...)` right alongside `config_handle.bound_to(...)` and
  `config_handle.bind(...)`, with strict isolation between independent handles.
- **Make nested overrides compose predictably.** Entering an inner override block should overlay
  the outer block rather than silently wiping sibling overrides set in a test fixture or enclosing
  scope.
- **Keep `load()` pure.** Plain `load()` / `load_async()` must continue to ignore active
  `LazyConfig` overrides (ADR `0028`).
- **Prevent silent callback disappearance.** Passing a lambda or local closure to `on_reload()`
  must work reliably by default; weak-reference auto-unsubscription should be an explicit opt-in
  for bound methods or long-lived handles where callers want GC-driven cleanup.

## Considered Options

### Scoped overrides

- **Option A: Keep `confiq.context.override()` / `async_override()` and document the caveats.**
  Preserves existing imports, but retains cross-handle interference, two separate function names,
  and surprising replace-on-nest behavior.
- **Option B (chosen): Move overrides onto `LazyConfig.override(data)` with a per-handle
  `ContextVar`, dual sync/async context-manager support, and stacked merging; retire
  `confiq.context`.** Each `LazyConfig` instance owns its own `ContextVar[_OverrideFrame | None]`.
  `handle.override(data)` returns a context manager supporting both `with` and `async with`, deep-
  merges inner overrides over outer overrides on entry, restores the prior frame on exit, and
  deletes the global `confiq.context` module.

### Reload callback references

- **Option A: Keep `blinker`'s default `weak=True` and document that callers must retain the
  disconnect callable or callback reference.** Leaves the lambda GC trap intact for first-time
  users.
- **Option B (chosen): Default `ConfigHandle.on_reload(subscriber, *, weak: bool = False)` to
  strong references, with explicit `weak=True` opt-in.** Lambdas and local closures stay alive
  until explicitly disconnected; callers who want weak-reference GC cleanup pass `weak=True`.

## Decision Outcome

Chosen options: **Option B** for both scoped overrides and reload callbacks.

1. **`LazyConfig.override(data)` (`_lazy.py`):**
   - Each `LazyConfig` instance creates a private `ContextVar[_OverrideFrame | None]` during
     initialization so overrides never leak across handles.
   - `handle.override(data)` eagerly validates, expands top-level dotted keys (ADR `0064`), and
     deep-copies `data` into a non-re-entrant `OverrideScope` (exported from `confiq`, subclassing
     `AbstractContextManager[None]` and `AbstractAsyncContextManager[None]`) implementing both
     `__enter__`/`__exit__` and `__aenter__`/`__aexit__`.
   - Entering a nested `handle.override(inner)` deep-merges `inner` over the active outer frame via
     `merge_sources()`, keeping non-colliding outer keys active and restoring the outer frame on
     exit.
   - `_BoundState.override_cache` remains a `WeakKeyDictionary[_OverrideFrame, T]` keyed on each
     frame object, so validated override snapshots are memoized per block entry and collected once
     the block exits.
   - `load()` and `load_async()` remain unaware of `LazyConfig`, preserving ADR `0028` purity.
2. **Retire `confiq.context`:**
   - Delete `src/confiq/context.py` and remove `context` from `confiq.__all__`.
3. **`ConfigHandle.on_reload(subscriber, *, weak: bool = False)` (`_handle.py`):**
   - Forward `weak=weak` to `self._sync_signal.connect(...)` or `self._async_signal.connect(...)`.
   - With the default `weak=False`, lambdas and local closures stay connected until the caller
     invokes the returned disconnect callable.
   - Passing `weak=True` opts into blinker's weak-reference lifetime for bound methods or objects
     that should unsubscribe automatically on garbage collection, and wraps the returned disconnect
     callable around a `WeakMethod` / `weakref.ref` so retaining `disconnect` does not pin the
     subscriber alive.

## Consequences

**Positive:**
- `LazyConfig` becomes self-contained: `bind()`, `bind_spec()`, `bind_value()`, `bound_to()`, and
  `override()` live together on the handle.
- Overrides cannot leak between two `LazyConfig` instances, and nested overrides in fixtures plus
  individual tests compose cleanly.
- One method (`handle.override(...)`) works with both `with` and `async with`.
- `handle.on_reload(lambda old, new: ...)` works as callers expect without silent GC loss, while
  `weak=True` remains one keyword argument away.

**Negative:**
- Breaking pre-1.0 removal of `confiq.context` (`override`, `async_override`, `current_override`).
  Acceptable pre-1.0 while the package has no external users.
- With `weak=False` as the default, subscribers registered on a long-lived `ConfigHandle` stay
  referenced until their disconnect callable is called (unless the caller passes `weak=True`).
