---
status: accepted
date: 2026-12-15
supersedes: "0033, 0039"
---

# Native Pydantic `Secret` Types Replace `ConfigField(secret=True)`

## Context and Problem Statement

ADR 0033 established an uncompromising rule: a declared secret must be a real guarantee or an
error, never a decoration. ADR 0039 then wired the refusal half — `SchemaAdapter.masks_secrets` /
`kind`, `enforce_secret_masking()`, and `SecretMaskingError` — rejecting `ConfigField(secret=True)`
on `TypedDict` while letting `BaseModel` and stdlib `@dataclass` pass.

Auditing the actual implementation exposed a sharp contradiction between two of confiq's own
principles:

1. **Schema non-invasion** (design_d §2 #8): `load()` returns an unmodified instance of the user's
   declared type — no wrapper, no base class, and **no monkeypatching `__repr__`** on user types.
2. **Refusal over degradation** (design_d §2 #4): `ConfigField(secret=True)` promised masked `repr`
   and error output on `BaseModel` and `@dataclass`, yet Pydantic knows nothing about `ConfigField`.
   Without mutating the user's `__repr__`, `repr(cfg)` on `Annotated[str, ConfigField(secret=True)]`
   still prints the plaintext secret even on a Pydantic `BaseModel`.

Meanwhile, Pydantic — already a mandatory core dependency because `TypeAdapter` is confiq's sole
validation engine (§4.5) — ships native value-level secret types: `pydantic.SecretStr`,
`pydantic.SecretBytes`, and generic `pydantic.Secret[T]`. Because masking lives on the _value_
rather than the container's `__repr__`:

- `repr(cfg)`, `str(cfg.password)`, `cfg.model_dump()`, `cfg.model_dump_json()`, and
  `dataclasses.asdict(cfg)` **all stay masked** automatically (`SecretStr('**********')` /
  `'**********'`).
- They work identically via `TypeAdapter` across **every** schema kind confiq supports — `BaseModel`,
  Pydantic dataclass, stdlib `@dataclass`, **and `TypedDict`**.
- The alternative non-monkeypatching mechanism — `Field(repr=False)` / `dataclasses.field(repr=False)`
  paired with `ConfigField(secret=True)` — only hides the field from `repr(cfg)`; it still leaks
  plaintext in `model_dump()`, `model_dump_json()`, `dataclasses.asdict()`, and direct `str()`
  formatting, creating the exact false sense of security ADR 0033 exists to prevent.

## Decision Drivers

- **Real secret guarantee over partial protection.** A secret flag that silently leaves `repr()` or
  `model_dump_json()` exposing plaintext is worse than having no flag at all.
- **No monkeypatching user schemas.** Modifying `__repr__` on user-declared classes violates schema
  non-invasion and interacts poorly with `frozen=True`, `slots=True`, and nested models.
- **One declaration point, no duplicate ceremony.** Pydantic is already a mandatory core dependency;
  inventing a parallel `ConfigField(secret=True)` mechanism duplicates a stronger primitive Pydantic
  already provides natively.
- **Uniform across schema kinds.** Value-level `Secret*` types close the `TypedDict` gap instead of
  maintaining a refusal-only exception hierarchy to guard against it.
- **Automatic confiq-side protection.** confiq still needs to know which schema paths are secrets so
  that `explain()` (ADR 0056) and validation/parser error paths never leak raw secret values.

## Considered Options

- **Option A (chosen): Native Pydantic `Secret*` types only; retire `ConfigField.secret`.** Users
  declare secrets with `pydantic.SecretStr`, `pydantic.SecretBytes`, or `pydantic.Secret[T]`
  (imported directly from `pydantic`, not re-exported by `confiq`). confiq detects `Secret*` field
  annotations automatically to mask values in `explain()` and prevent leaking secret inputs in
  validation/parser errors.
- **Option B: Verify-don't-mutate (`ConfigField(secret=True)` requires `Secret*` or `repr=False`).**
  Keep `ConfigField(secret=True)` and refuse at load unless the field uses `Secret*` or
  `Field(repr=False)` / `field(repr=False)`. Rejected: `repr=False` still leaks plaintext through
  `model_dump()`, `model_dump_json()`, `asdict()`, and `str(cfg.field)`, giving a weaker guarantee
  under a `secret=True` label.
- **Option C: Monkeypatch `__repr__` on user models/dataclasses.** Rejected: violates schema
  non-invasion, still fails on `TypedDict`, and still leaks on serialization and direct field access.

## Decision Outcome

Chosen option: **Option A**.

### What changes

1. **Retire `ConfigField.secret` and the masking-refusal machinery:**
   - Remove `secret: bool = False` from `ConfigField` (`ConfigField` now carries only `parser`).
   - Remove `SecretMaskingError`, `confiq.adapter._secret_masking` (`enforce_secret_masking`), and
     the `masks_secrets` / `kind` protocol attributes added to `SchemaAdapter` by ADR 0039.
   - `SchemaAdapter` returns to its minimal two-method protocol (`field_metadata()` and `validate()`).
2. **Native Pydantic `Secret*` types are the sole secret declaration:**
   - Users import `SecretStr`, `SecretBytes`, or `Secret[T]` directly from `pydantic` — `confiq`
     does **not** re-export them (keeping `confiq` out of domain-type imports, consistent with
     schema non-invasion and the existing pattern for `BaseModel`/`ConfigDict`).
   - Secret masking in the §3 schema gradient is now **full** across all typed schema kinds
     (`BaseModel`, Pydantic dataclass, stdlib `@dataclass`, and `TypedDict`).
3. **Automatic secret-path detection in confiq:**
   - The adapter/path-table layer inspects resolved field annotations to identify secret paths — any
     field whose type is `pydantic.Secret`, `SecretStr`, `SecretBytes` (including union/optional
     wrappers such as `SecretStr | None`, and `Annotated` / `Required` / `NotRequired` wrappers).
   - `explain()` / `explain_async()` (ADR 0056) automatically mask those paths so plaintext never
     appears in `Explanation` entries or formatted output.
   - Validation and parser failure paths scrub or suppress raw input values on detected secret paths
     so chained Pydantic `ValidationError` details (`input_value=...`) do not leak secrets into logs
     or tracebacks.

### Consequences

**Positive:**

- Secrets are genuinely masked everywhere — `repr()`, `str()`, `model_dump()`, `model_dump_json()`,
  `dataclasses.asdict()`, `explain()`, and error paths — with zero monkeypatching.
- `TypedDict` schemas gain full secret masking instead of being refused at load.
- The `SchemaAdapter` protocol shrinks back to two methods (`field_metadata()` + `validate()`),
  making third-party schema adapters simpler to write.
- One declaration point: users declare `password: SecretStr` once instead of layering `ConfigField`
  metadata onto a `str`.

**Negative:**

- Call sites that consume a secret must call `.get_secret_value()` explicitly rather than treating
  the attribute as a bare `str`. Accepted: explicit unwrapping at the consumption boundary is the
  mechanism that prevents accidental logging or serialization leaks.
- A stdlib `@dataclass` or `TypedDict` schema with a secret field imports `SecretStr` from
  `pydantic` (already a mandatory core dependency). Accepted: the alternative `ConfigField(secret=True)`
  already required importing `ConfigField` from `confiq` into the same schema file.
- Removing `ConfigField.secret` and `SecretMaskingError` is a breaking API change against the
  pre-release alpha surface.

## Relationship to Prior ADRs

**Supersedes ADR 0033 and ADR 0039.** Preserves ADR 0033's governing principle ("never silently
provide a weaker secret guarantee than the user believes they have"), but achieves it by relying on
Pydantic's native value-level `Secret*` types across all schema kinds rather than maintaining a
`ConfigField(secret=True)` flag and an adapter-level refusal mechanism. Feeds directly into
**ADR 0056** (`explain()` masking).
