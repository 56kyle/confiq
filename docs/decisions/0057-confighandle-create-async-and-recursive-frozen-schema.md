---
status: accepted
date: 2026-12-15
amends: "0018, 0050, 0051"
---

# `ConfigHandle`: Async Construction (`create_async`) and Recursive Nested Frozen-Schema Enforcement

## Context and Problem Statement

Auditing `ConfigHandle` after Stages 6 and 8 surfaced two gaps in its construction-time contract:

1. **Async construction gap.** ADR 0018 replaced `ConfigHandle.create()` with `__init__(spec)`
   before `AsyncSource` / `load_async()` (ADR 0047) and `reload_async()` (ADR 0050) existed.
   `ConfigHandle.__init__` eagerly runs synchronous `load(self._spec)`. Because Python forbids
   `async def __init__`, a caller holding a `ResolutionSpec` with an `AsyncSource` **cannot
   construct a `ConfigHandle` at all** — `__init__` immediately raises `ConfiqError` before
   `reload_async()` can ever be reached. Even with sync-only sources, an async service starting up
   inside an event loop (e.g., a FastAPI lifespan) is forced into a blocking initial load on the
   loop.
2. **Shallow frozen-schema check.** ADR 0018 and ADR 0051 enforce frozenness on `spec.schema` to
   underpin `ConfigHandle.current`'s lock-free read guarantee (design_d §9.1), but
   `_require_frozen_schema` inspects only the **root** schema class. Because Python's `frozen=True`
   on both Pydantic `BaseModel` and stdlib `@dataclass` is shallow, a frozen root `Settings`
   containing a non-frozen nested `Database(BaseModel)` (or a nested `TypedDict`) passes
   construction silently — allowing `handle.current.database.host = ...` to mutate shared state
   across threads or tasks. This is the single most common accidental mistake when declaring nested
   frozen configs (even `design_d.md` §4.2's own example initially forgot `frozen=True` on
   `Database`).

## Decision Drivers

- **Complete the async lifecycle without color drift (ADR 0035, 0047, 0050).** `load` /
  `load_async` and `reload` / `reload_async` are symmetric color pairs; `ConfigHandle` construction
  needs the matching async counterpart, sharing all pre-load checks and internal wiring with
  `__init__`.
- **Refusal over degradation on the live shared path (ADR 0034).** Catching a forgotten
  `frozen=True` on a nested sub-config at construction time with a clear message naming the nested
  path and remediation is high-value and low-cost — confiq already walks nested schema structs to
  build the path table.
- **Pragmatic Python boundary on containers.** Python has no transitive `const`; forbidding
  ordinary collection fields (`list[str]`, `dict[str, str]`) on frozen models would force users to
  rewrite idiomatic schemas into `tuple` / `frozenset` / `MappingProxyType` everywhere. Checking
  nested _schema structs_ catches accidental mutable sub-configs without fighting Python's type
  system.
- **No premature escape hatch.** Adding a strict check without an opt-out knob keeps the guarantee
  honest; if a compelling third-party non-frozen nested-model case emerges later, adding an opt-out
  is strictly additive.

## Considered Options

### Async construction

- **Option A (chosen): Add `@classmethod async def create_async(cls, spec: ResolutionSpec[T]) -> ConfigHandle[T]`.**
  Keep `ConfigHandle(spec)` for sync callers; add `create_async(spec)` for async specs and
  non-blocking startup.
- **Option B: Lazy initial load (defer `load()` until first `.current` / `reload()`).** Rejected:
  breaks `ConfigHandle`'s eager-valid-snapshot invariant (every constructed handle has a valid
  `.current` immediately) and turns `.current` into a potentially failing / I/O-performing property.

### Frozen-schema depth

- **Option A (chosen): Strict recursive check across nested schema structs, permissive on containers.**
  Verify frozenness on the root schema and every nested `BaseModel`, Pydantic dataclass, and stdlib
  `@dataclass` reachable in the schema tree (and reject nested `TypedDict`s), raising `SchemaError`
  naming the offending path and remediation. Normal collection fields (`list`, `dict`, `set`) remain
  allowed and documented as Python's standard shallow-container boundary. No opt-out knob.
- **Option B: Shallow check (root only, matching Pydantic and `dataclasses`).** Rejected: misses the
  most frequent real-world mistake (forgetting `frozen=True` on a nested config class) even though
  confiq already walks nested schemas.
- **Option C: Strict deep immutability (also rejecting `list`/`dict`/`set` fields).** Rejected:
  un-Pythonic and hostile to ordinary configuration schemas.
- **Option D: Recursive check with an `allow_mutable_nested=True` opt-out knob.** Deferred: no
  compelling use case yet, and an opt-out can be added additively later if one arises.

## Decision Outcome

### 1. `ConfigHandle.create_async(spec)`

```python
class ConfigHandle(Generic[T]):
    def __init__(self, spec: ResolutionSpec[T]) -> None: ...

    @classmethod
    async def create_async(cls, spec: ResolutionSpec[T]) -> ConfigHandle[T]: ...
```

- Both `__init__` and `create_async` run the exact same upfront guards before any I/O:
  `import_optional("blinker", extra="reload")` and recursive frozen-schema validation.
- `__init__` resolves the initial snapshot via `load(spec)`; `create_async` resolves it via
  `await load_async(spec)`. Both construct the instance through a shared internal helper so state
  initialization cannot drift (ADR 0035).
- Calling sync `handle.reload()` on a handle whose `spec` contains an `AsyncSource` refuses loudly
  with a message directing the caller to `reload_async()`.

### 2. Strict recursive frozen-schema validation

`_require_frozen_schema` walks the root schema and all nested schema structs (reusing the same
nested-kind recursion rules as ADR 0026's path table — fixed nested `BaseModel`, Pydantic
dataclass, stdlib `@dataclass`, and `TypedDict` fields, stopping at scalars, collections, and
unions):

- Root must be a frozen `BaseModel` or frozen dataclass (unchanged from ADR 0051; `None`/schemaless
  and `TypedDict` refused with `SchemaError`).
- Every reachable nested `BaseModel` must have `model_config.get("frozen", False) is True`.
- Every reachable nested stdlib or Pydantic dataclass must have `__dataclass_params__.frozen is True`.
- Any reachable nested `TypedDict` is refused with `SchemaError` (it cannot express frozenness).
- Refusals name the dotted field path, the offending nested schema class, and the exact fix
  (`Set model_config = ConfigDict(frozen=True)` / `Declare it with @dataclass(frozen=True)` /
  `Use a frozen pydantic model or frozen dataclass`).
- Plain collection fields (`list`, `dict`, `set`) are **not** rejected; design_d §9.1 documents that
  Python's shallow-container mutability remains a caller discipline (avoid mutating container fields
  in place on `handle.current`).

### Consequences

**Positive:**

- `ConfigHandle` can now wrap `ResolutionSpec`s containing `AsyncSource`s and initialize without
  blocking an active event loop.
- Accidentally forgetting `frozen=True` on a nested sub-config (or nesting a `TypedDict`) fails
  loudly at handle construction with the exact dotted path and fix.
- Keeps ordinary `list` / `dict` fields usable on `ConfigHandle` schemas.

**Negative:**

- A user whose schema embeds an unmodifiable third-party non-frozen `BaseModel` or dataclass cannot
  pass it directly to `ConfigHandle` without wrapping or copying it into a frozen schema. Accepted:
  if this proves a real pain point, an explicit opt-out can be added non-breakingly later.
- Collection-typed elements (`list[MutableModel]`) and union branches (`MutableModel | None`) are
  not traversed by the fixed-path walk (same boundary as ADR 0026). Documented honestly alongside
  the shallow-container caveat rather than claiming total Python memory immutability.

## Relationship to Prior ADRs

**Amends ADR 0018, ADR 0050, and ADR 0051.** Adds `create_async(spec)` alongside ADR 0018's
`__init__(spec)` to close the async-source construction gap left after ADR 0047/0050, and extends
ADR 0018/0051's construction-time frozen-schema check from root-only to recursive across nested
schema structs.
