---
status: accepted
date: 2026-12-15
---

# Resolution Observability: `explain()` / `explain_async()` With Override Trails and Automatic Secret Masking

## Context and Problem Statement

design_d §14.2 #4 left resolution observability open as a candidate feature, and ADR 0043 resolved
only its _structural_ half — retaining `ResolvedSnapshot` at the color-agnostic resolver seam so
a future `explain()` would be a projection rather than a pipeline retrofit.

Since ADR 0043, several foundational decisions leaned directly on success-path observability to
justify refusing heavier features:

- **ADR 0036** removed `MergeMode.FILL`, citing provenance visibility as the diagnostic answer to
  source-order mistakes.
- **ADR 0048** refused per-field source opt-out (Model 2) for foreign-key collisions, explicitly
  stating that _"the foreign-key-collision hazard has a Model-1 answer: visibility (`explain()`), not
  per-field walls."_

Until `explain()` ships, provenance surfaces only on failure (`ConfigValidationError` /
`MissingConfigError`), leaving the library's central legibility promise incomplete on the success
path. This ADR specifies the public surface, return shape, override-trail semantics, and secret
masking rules, closing design_d §14.2 #4.

## Decision Drivers

- **Completing the Model-1 legibility promise.** A user debugging "why didn't my change in
  `config.toml` take effect?" needs to see not only which source won a leaf, but also which lower
  sources were shadowed by it — on a successful load.
- **No `explain(cfg)` after the fact.** Under schema non-invasion (design_d §2 #8), `load()`
  returns a plain instance of the user's declared type with no hidden provenance attached. Explaining
  resolution therefore takes the same `ResolutionSpec` / `(schema, sources)` inputs as `load()` and
  drives the resolver.
- **Color symmetry without drift (ADR 0013, 0035, 0047).** Fetching sources can involve
  `AsyncSource`s or non-blocking I/O on a running event loop; sync `explain()` cannot bridge async
  sources (ADR 0013), and async apps need to explain their real production `ResolutionSpec`s. Both
  colors stay thin shells over the same `_resolve_from_fetched` + explanation-builder core.
- **No duplicate resolution.** Returning the resolved `value: T` alongside the explanation lets a
  caller explain/log configuration at startup and immediately use the resulting config without
  fetching and validating twice.
- **Automatic secret safety (ADR 0055).** Explaining config at startup or in diagnostic logs must
  never expose plaintext secrets.

## Considered Options

- **Option A (chosen): `explain()` and `explain_async()` returning a structured frozen
  `Explanation[T]` with per-leaf override trails, schema defaults, and automatic secret masking.**
- **Option B: Return a formatted `str` only.** Rejected: callers writing structured logs, CLI
  diagnostic commands, or tests would be forced to parse formatted text; a structured frozen
  dataclass with a clean `__str__` serves both programmatic inspection and human display.
- **Option C: Track winning source only (no override trail).** Rejected: answers "where did this
  value come from?" but misses the equally common debugging question "what did it override?" Recording
  shadowed sources during merge costs only a few lines in `_merge.py` and makes the cascade fully
  auditable.
- **Option D: Sync `explain()` only.** Rejected: excludes any `ResolutionSpec` containing an
  `AsyncSource`, forcing users back onto workarounds that corrupt provenance (ADR 0047).

## Decision Outcome

Chosen option: **Option A**.

### Public entry points

`explain()` and `explain_async()` mirror `load()` and `load_async()` identically (spec form and
convenience form, including `schema=None` schemaless):

```python
@overload
def explain(spec: ResolutionSpec[T], /) -> Explanation[T]: ...
@overload
def explain(
    schema: type[T],
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: PluginList = (),
) -> Explanation[T]: ...
@overload
def explain(
    schema: None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: PluginList = (),
) -> Explanation[SchemalessConfig]: ...
```

`explain_async()` carries the matching overloads accepting `Sequence[Source]`. Both are thin shells
over `_resolve_from_fetched` (ADR 0043) plus one shared `_build_explanation` projection, so the two
colors cannot drift (ADR 0035).

### Return shape

```python
@dataclass(frozen=True)
class FieldOrigin:
    path: str                           # dotted path in the schema path-table key space
    value: object                       # resolved value, or masked sentinel ("**********") if secret
    source: str | None                  # winning source name, or None when from schema default
    shadowed: tuple[str, ...] = ()      # lower-precedence source names overridden at this leaf (low → high)
    is_secret: bool = False             # True when detected as a Pydantic Secret* field (ADR 0055)

@dataclass(frozen=True)
class Explanation(Generic[T]):
    value: T                            # the validated config value (identical to load())
    entries: tuple[FieldOrigin, ...]    # sorted by dotted path for deterministic rendering
    def __str__(self) -> str: ...       # human-readable table/lines showing path, value, winner, and shadowed trail
```

### Behavioral contract

1. **Override trail tracked in merge.** `_merge.py` records both the winning source and every
   lower-precedence source that previously contributed to the same leaf (purged alongside provenance
   when a subtree is replaced wholesale by a scalar, ADR 0037). `ResolvedSnapshot` carries this
   history alongside `provenance`.
2. **Schema defaults included.** For typed schemas, leaves present in the validated `value` that no
   source contributed appear in `entries` with `source=None` and `shadowed=()` (rendered as
   `<default>` in `str(explanation)`), giving the complete picture of the live configuration.
3. **Validation matches `load()`.** `explain()` validates through the adapter just like `load()`,
   raising `MissingConfigError` or `ConfigValidationError` (with provenance) on invalid config. For
   debugging raw merges before validation, `explain(None, sources)` runs in schemaless mode (ADR 0038)
   and skips env/dotenv alias-target validation because there is no schema path table.
4. **Automatic secret masking (ADR 0055).** Any leaf whose schema field annotation is a Pydantic
   `Secret` / `SecretStr` / `SecretBytes` (including union/optional forms such as `SecretStr | None`)
   sets `is_secret=True` and replaces `FieldOrigin.value` with the masked placeholder `"**********"`
   (matching Pydantic's `SecretStr` repr) when non-`None`. Plaintext secrets never enter
   `FieldOrigin.value` or `str(explanation)`. (`Explanation.value` still holds the real validated
   `T`, whose `SecretStr` attribute masks itself.) In schemaless mode (`schema=None`), there are no
   field annotations, so no fields are marked secret.

### Consequences

**Positive:**

- Closes design_d §14.2 #4 and delivers the success-path observability that ADR 0036 and ADR 0048
  rely on.
- Full override trails answer "why was my config file / lower layer ignored?" in one call.
- Structured `Explanation[T]` supports startup logging, CLI `--show-config` diagnostics, and tests
  without parsing strings, while `str(explanation)` gives immediate human readability.
- Returning `value: T` prevents double-fetching when an application explains and then uses config.
- Zero color drift: sync and async share both `_resolve_from_fetched` and `_build_explanation`.

**Negative:**

- `_merge.py` maintains a small shadowed-source list per leaf in addition to the winning source.
  Negligible cost for config-sized mappings.
- Adds `explain`, `explain_async`, `Explanation`, and `FieldOrigin` to the public API surface.
  Justified: legibility is a governing ideal (§2 #3) and provenance visibility is §1 criterion 4.

## Relationship to Prior ADRs

**Completes ADR 0043** (which retained `ResolvedSnapshot` at `_resolve_from_fetched` specifically
for this projection) and resolves **design_d §14.2 #4**. Builds on **ADR 0055** (automatic secret
detection via Pydantic `Secret*` types), **ADR 0035** (color-agnostic shared core), and **ADR 0048**
(positional cascade visibility).
