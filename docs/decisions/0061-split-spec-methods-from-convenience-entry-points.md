---
status: accepted
date: 2026-12-21
amends: "0017, 0046, 0056, 0059"
---

# Move Spec Execution onto `ResolutionSpec` Methods and Split `LazyConfig.from_spec()`

## Context and Problem Statement

ADRs `0017`, `0046`, `0056`, and `0059` overloaded every top-level resolution entry point (`load()`,
`load_async()`, `explain()`, `explain_async()`) and `LazyConfig.__init__()` to accept **two
different call shapes** on the same function name:

1. A prebuilt `ResolutionSpec[T]` (positional or `spec=` keyword).
2. Unpacked convenience arguments `(schema, sources, *, profile=None, plugins=())` (where `schema`
   may also be `None` for schemaless resolution).

Supporting both shapes on 5 entry points created signature and diagnostic complexity:

- **19 `@overload` declarations**, an `Unset` sentinel enum, `spec_from_args()`,
  `_require_spec_alone()`, and `_require_resolution_spec()` solely to disambiguate argument shapes
  at runtime.
- **Noisy static type-checker errors:** passing an invalid argument (such as `load(spec, profile="prod")`
  or an `AsyncSource` into `load()`) caused type checkers to dump all 4
  overload signatures and fall back to confusing union return types.
- **Inside-out spec chaining:** once ADRs `0059` and `0060` moved `with_sources()` and
  `with_overrides()` onto `ResolutionSpec`, callers had to nest free functions around fluent spec
  methods (`load(spec.with_overrides({"port": 9000}))`) instead of reading left-to-right.

## Decision Drivers

- **Single unambiguous call shape per function or method.** Callers and type checkers should never
  have to untangle mutually exclusive parameter sets (`spec=` vs `schema=`/`sources=`).
- **Preserve one-shot quickstart ergonomics and static sync checking.** `load(Settings, sources=[...])`
  must remain a clean one-liner that statically rejects `AsyncSource` via `Sequence[SyncCapable]`.
- **Keep the top-level namespace small.** Avoid doubling the top-level entry points with
  `load_spec()`, `load_spec_async()`, `explain_spec()`, and `explain_spec_async()`.
- **Preserve ADR 0001's value-first contract.** `ResolutionSpec` remains frozen and immutable, and
  executing it still returns the caller's plain typed `T` (never a library wrapper).

## Considered Options

- **Option A: Keep dual-shape overloaded entry points (`load(spec)` and `load(schema, sources)`).**
  Keeps `ResolutionSpec` strictly I/O-free passive data, but permanently retains 19 overloads, the
  `Unset` sentinel, runtime `spec_from_args()` dispatch, and muddy multi-overload type errors.
- **Option B: Separate top-level spec functions (`load_spec`, `load_spec_async`, `explain_spec`,
  `explain_spec_async`).** Keeps `ResolutionSpec` passive data and removes dual-shape overloads,
  but doubles the top-level function count from 4 to 8.
- **Option C (chosen): Move spec execution onto `ResolutionSpec` methods (`spec.load()`,
  `await spec.load_async()`, `spec.explain()`, `await spec.explain_async()`), add
  `LazyConfig.from_spec(spec)`, and narrow top-level `load()` / `load_async()` / `explain()` /
  `explain_async()` / `LazyConfig.__init__()` to `(schema, sources, *, profile=None, plugins=())`.**
  Adds no new top-level names, deletes `Unset` and `spec_from_args()`, and cuts overloads from 19
  to 8 (`LazyConfig` drops to 0). Execution methods compose left-to-right with `spec.with_sources()`
  and `spec.with_overrides()`, matching how `pathlib.Path` pairs pure `with_suffix()` with boundary
  I/O `read_bytes()`.
- **Option D: Drop the convenience form and require `ResolutionSpec` everywhere.** Eliminates all
  overloads, but adds `ResolutionSpec(...)` ceremony to every simple script and loses static
  `SyncCapable` checking on `load(Settings, [...])`.

## Decision Outcome

Chosen option: **Option C**.

1. **`ResolutionSpec[T]` (`_load.py`)** enforces a non-`None` schema type in `__init__`
   (`ResolutionSpec.schemaless()` is the sole schemaless constructor, backing the `schema is None`
   ⇔ `T is SchemalessConfig` invariant) and gains four execution methods:
   - `spec.load() -> T`
   - `await spec.load_async() -> T`
   - `spec.explain() -> Explanation[T]`
   - `await spec.explain_async() -> Explanation[T]`
2. **Top-level `load()`, `load_async()`, `explain()`, `explain_async()` (`_load.py`)** accept only
   `(schema, sources, *, profile=None, plugins=())` (keeping 2 clean overloads with identical
   parameter names for `schema: type[T]` vs `schema: None -> SchemalessConfig`). Each builds a
   `ResolutionSpec` internally to preserve structural parity with `ResolutionSpec` and `ConfigHandle`.
3. **`LazyConfig[T]` (`_lazy.py`)** takes `(schema, sources, *, profile=None, plugins=())` in
   `__init__` (0 overloads) and provides `@classmethod def from_spec(cls, spec: ResolutionSpec[T]) -> LazyConfig[T]`.
4. **`ConfigHandle` (`_handle.py`)** continues to take `spec: ResolutionSpec[T]` in `__init__` and
   `create_async()`, calling `spec.load()` / `await spec.load_async()` internally.
5. **Removed internal dispatch glue:** Delete `Unset`, `UNSET`, `spec_from_args()`,
   `_require_spec_alone()`, and `_require_resolution_spec()`. Keep a focused
   `require_resolution_spec()` boundary check for `LazyConfig.from_spec()`, `LazyConfig.bind_spec()`,
   `ConfigHandle()`, and `ConfigHandle.create_async()`.

## Consequences

**Positive:**
- Overloads drop from 19 to 8 (`LazyConfig` drops to 0); zero sentinel or runtime arg-shape
  dispatch remains.
- Type-checker errors on caller mistakes point directly to the offending parameter instead of
  dumping 4 incompatible overloads.
- Fluent left-to-right composition: `spec.with_overrides({"port": 9000}).load()` and
  `spec.with_sources(TyperSource()).explain()`.
- `LazyConfig.from_spec(spec)` and `ConfigHandle(spec)` both accept `spec` positionally or by
  keyword without overload tricks.

**Negative:**
- `ResolutionSpec` now carries boundary I/O methods alongside its pure `with_sources()` /
  `with_overrides()` methods (same trade-off as `pathlib.Path`).
- Enforcing a non-`None` schema type in `ResolutionSpec.__init__` means `dataclasses.replace()`
  raises `TypeError` on schemaless specs (because `replace()` invokes `__init__`). Callers compose
  schemaless specs with `with_sources()`, `with_overrides()`, or `ResolutionSpec.schemaless()`.
- Breaking pre-1.0 change for callers using `load(spec)`, `load_async(spec)`, `explain(spec)`,
  `explain_async(spec)`, `LazyConfig(spec)`, or `ResolutionSpec(None, ...)`. Acceptable pre-1.0
  with no external users.
