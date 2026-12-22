---
status: accepted
date: 2026-12-22
amends: "0030, 0038, 0061"
---

# Use `SchemalessConfig` as a First-Class Schema Type and Retire `schema=None`

## Context and Problem Statement

ADR `0038` represented schemaless mode with a `schema=None` sentinel and accepted an internal
`T | SchemalessConfig` return union hidden behind public `@overload` declarations.

Once ADR `0061` moved `load()`, `load_async()`, `explain()`, and `explain_async()` onto
`ResolutionSpec[T]`, encoding schemaless mode as `None` instead of a type caused widespread typing
friction:

- **Five `cast(...)` calls inside `ResolutionSpec`:** Python cannot prove that `self.schema is None`
  implies `T = SchemalessConfig`, so all four execution methods and `ResolutionSpec.schemaless()`
  had to force their return types with `cast(...)`.
- **`init=False` workaround breaking `dataclasses.replace()`:** Enforcing the
  `schema is None ⇔ T is SchemalessConfig` invariant required replacing dataclass `__init__` with
  manual `_from_fields()` allocation, which caused `dataclasses.replace()` to fail on schemaless
  specs.
- **Pervasive `| None` and `| SchemalessConfig` unions:** `_resolve.py`, `_hookspecs.py` (3
  overloads), `_explain.py`, `_lazy.py`, `_handle.py`, and `_path_table.py` all carried `| None`
  branches. `LazyConfig._init_from_spec()` had to pass `schema` separately alongside `spec`, and
  top-level entry points still required 8 `@overload` declarations.

## Decision Drivers

- **Eliminate forced casts in `ResolutionSpec`.** Repeated `cast(...)` calls across a single class
  signal a type-modeling flaw rather than an unavoidable typing edge.
- **Keep one uniform mental model for `schema`.** Every schema type `T` passed to `load()`,
  `explain()`, or `ResolutionSpec` should map cleanly to a `SchemaAdapter[T]` and return `T`.
- **Keep the public surface minimal.** Avoid duplicating spec classes or retaining `@overload`
  boilerplate once no dual-type dispatch remains.
- **Restore standard frozen-dataclass ergonomics.** `ResolutionSpec` should remain a standard
  `@dataclass(frozen=True)` supporting `dataclasses.replace()` on every spec, including schemaless.

## Considered Options

- **Option A: Keep `schema=None` with `init=False` and `cast(...)` guards.** Preserves the
  `load(None, sources)` spelling, but keeps 5 casts in `_load.py`, 11 overloads across `_load.py`
  and `_hookspecs.py`, and breaks `dataclasses.replace()` on schemaless specs.
- **Option B: Split into `ResolutionSpec[T]` and a separate `SchemalessSpec` class.** Removes the
  casts in `_load.py` and statically rejects schemaless specs from `ConfigHandle` and
  `LazyConfig.from_spec()`, but duplicates all 9 shared spec fields and methods across two public
  classes and leaves `T | SchemalessConfig` unions in `_resolve.py` and `_hookspecs.py`.
- **Option C: Use `SchemalessConfig` internally while keeping `load(None, ...)` overloads at the
  public edge.** Removes the 5 casts in `_load.py` and all internal `| None` unions, but retains 8
  public `@overload`s solely to translate `None` into `SchemalessConfig`.
- **Option D (chosen): Make `SchemalessConfig` a first-class schema type everywhere and retire
  `schema=None`.** `_BuiltinAdapters` claims `schema is SchemalessConfig` with `SchemalessAdapter()`.
  Callers pass `SchemalessConfig` directly (`load(SchemalessConfig, sources)`,
  `ResolutionSpec(SchemalessConfig, sources)`) or use `ResolutionSpec.schemaless(sources)`.

## Decision Outcome

Chosen option: **Option D**.

1. **`_BuiltinAdapters` (`_hookspecs.py`)** claims `schema is SchemalessConfig` with
   `SchemalessAdapter()`, and `resolve_schema_adapter()` removes all 3 `@overload`s to keep a
   single `schema: type[T] -> SchemaAdapter[T]` signature.
2. **Resolver & explanation pipeline (`_resolve.py`, `_explain.py`, `_path_table.py`)** accept
   `schema: type[T]` (never `None`), return `T` / `Explanation[T]`, and check
   `schema is SchemalessConfig` where schemaless behavior differs (skipping alias target validation
   and projecting snapshot leaves in `build_explanation()`).
3. **`ResolutionSpec[T]` (`_load.py`)** returns to standard `@dataclass(frozen=True)` with
   `schema: type[T]`, deleting all 5 `cast(...)` calls, `init=False`, `_assign_fields()`,
   `_from_fields()`, and `_build_spec()`. `ResolutionSpec.schemaless()` becomes a `@staticmethod`
   convenience returning `ResolutionSpec(SchemalessConfig, sources, profile, plugins)`.
4. **Top-level `load()`, `load_async()`, `explain()`, `explain_async()` (`_load.py`)** accept
   `schema: type[T]` with zero `@overload`s and delegate directly to `ResolutionSpec`.
5. **Lifecycle guards (`_handle.py`, `_lazy.py`)** check `schema is SchemalessConfig` instead of
   `schema is None`, and `LazyConfig` drops its redundant `_schema` attribute and `_init_from_spec()`
   `schema` parameter.

## Consequences

**Positive:**
- Total `@overload` declarations across `src/confiq/` drop from 11 to **0** (down from 22 before
  ADR `0061`).
- All 5 `cast(...)` calls in `_load.py` are deleted; `ResolutionSpec` needs zero casts.
- `ResolutionSpec` is again a plain `@dataclass(frozen=True)`, so `dataclasses.replace()` works on
  both typed and schemaless specs.
- Call sites are self-documenting: `load(SchemalessConfig, sources)` states its return type
  explicitly rather than relying on `None`.

**Negative:**
- Callers requesting schemaless resolution via `load()` or `explain()` must import
  `SchemalessConfig` (or call `ResolutionSpec.schemaless(sources).load()`).
- Breaking pre-1.0 change for callers passing `schema=None` (raises `TypeError` pointing to
  `SchemalessConfig` and `ResolutionSpec.schemaless()`). This breakage is acceptable pre-1.0 while
  there are no external users.
