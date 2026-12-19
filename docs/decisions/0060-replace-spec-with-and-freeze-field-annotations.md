---
status: accepted
date: 2026-12-19
amends: "0023, 0026, 0028, 0059"
---

# Replace `spec_with()` with `ResolutionSpec.with_overrides()` and Freeze `FieldAnnotations`

## Context and Problem Statement

During a package-wide quality pass over `src/confiq/` (branch `feature/quality-pass`), two small API
asymmetries surfaced in the pre-1.0 public contract:

1. **Asymmetric `ResolutionSpec` composition helpers.** ADR 0028 introduced a top-level function
   `spec_with(spec, overrides)` while ADR 0059 added an instance method
   `ResolutionSpec.with_sources(*extra_sources)`. Callers chaining spec transformations had to mix
   a free function and a method for closely related operations on the same immutable value, and
   `spec_with`'s synthetic source name (`"spec_with"`) exposed the helper's function name rather
   than its semantic role.
2. **Mutable `list[Any]` values in `FieldAnnotations`.** ADRs 0023 and 0026 defined
   `FieldAnnotations: TypeAlias = Mapping[str, list[Any]]`. Every other pipeline boundary type in
   `confiq` uses immutable `tuple` collections (`Plugins`, `ErrorContext.sources`,
   `Explanation.entries`, `ResolvedSnapshot.shadowed`). Returning `list[Any]` leaked mutable state
   from the schema path table and loosened element typing to `Any`.

## Decision Drivers

- **Consistent fluent API on `ResolutionSpec`.** Derived-spec constructors belong together as
  methods on `ResolutionSpec`, keeping the top-level `confiq` namespace minimal.
- **Immutability across pipeline boundaries.** All internal and plugin boundary contracts should
  share the same immutable-tuple discipline without affecting Python's shallow-container boundary
  for user schema fields (ADR 0057).
- **Minimal pre-1.0 compatibility surface.** With no external users yet, clean contracts take
  priority over carrying deprecated aliases.

## Considered Options

### `ResolutionSpec` override helper

- **Option A (chosen): Replace top-level `spec_with(spec, overrides)` with
  `ResolutionSpec.with_overrides(overrides)` using synthetic source name `"overrides"`.**
  Pairs symmetrically with `ResolutionSpec.with_sources(*extra_sources)`, supports fluent chaining
  (`spec.with_sources(TyperSource()).with_overrides(...)`), shrinks the top-level export list, and
  gives `explain()` / error diagnostics a self-explanatory source label (`"overrides"`).
- **Option B: Add `ResolutionSpec.with_overrides()` while keeping `spec_with()` as a thin alias.**
  Rejected: leaves two public ways to perform the same trivial operation pre-1.0 with no users
  relying on the old spelling.
- **Option C: Keep top-level `spec_with()` only.** Rejected: preserves the method-vs-function
  asymmetry against `with_sources()`.

### `FieldAnnotations` value type

- **Option A (chosen): Tighten `FieldAnnotations` to `Mapping[str, tuple[object, ...]]`.**
  Matches `Plugins` and all frozen pipeline dataclasses, prevents accidental in-place mutation of
  path-table entries, and replaces loose `Any` elements with `object`.
- **Option B: Widen `FieldAnnotations` to `Mapping[str, Sequence[object]]`.** Rejected: permits
  adapters to return mutable lists and breaks exact tuple equality expectations across callers.
- **Option C: Keep `Mapping[str, list[Any]]`.** Rejected: retains the sole mutable container in
  the pipeline type surface.

## Decision Outcome

1. **Retire `confiq.spec_with`** and add
   `ResolutionSpec.with_overrides(self, overrides: Mapping[str, Any]) -> ResolutionSpec[T]`,
   delegating to `self.with_sources(MemorySource(overrides, name="overrides"))`.
2. **Freeze `FieldAnnotations`** in `confiq._types` to `Mapping[str, tuple[object, ...]]`,
   updating `build_path_table()` and built-in adapters to emit immutable tuples of `Annotated`
   extras.

## Consequences

**Positive:**
- Uniform method-based composition on `ResolutionSpec` (`schemaless()`, `with_sources()`,
  `with_overrides()`).
- Cleaner diagnostic provenance (`from overrides` rather than `from spec_with`).
- Uniform immutable tuple discipline across all pipeline boundary types, with zero `Any` in
  `FieldAnnotations`.

**Negative:**
- Breaking change for any caller importing `confiq.spec_with` or custom `SchemaAdapter` plugin
  returning `dict[str, list[Any]]` from `field_metadata()`. Acceptable pre-1.0 with no external
  users.
