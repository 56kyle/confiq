# `confiq` — Design Specification

> A configuration library for Python that treats configuration as an immutable, typed
> value computed from an explicit, ordered list of sources — and treats the command line
> and the test suite as first-class parts of that computation rather than afterthoughts.

This document is the standalone design specification for `confiq`. Decision rationale lives
in the ADRs under `docs/decisions/`. All signature and scope questions in §14
are resolved.

---

## 1. Purpose and scope

`confiq` reconciles three things that are normally wired together by hand and break
independently: **configuration**, the **command line**, and the **test suite**.

Stated sharply: when an application has a typed config schema and an existing CLI, a
single value can end up declared in up to **three places** — the schema default, the CLI
option default, and the test fixture — and the wiring between those places is
hand-maintained state that breaks invisibly.

The motivating pain is concrete: building an application with `pydantic-settings` and a CLI
framework means maintaining the state relationship between config and CLI by hand, and then
fighting that same global state in `pytest` — rebuilding fixtures, leaking environment
variables between tests, monkeypatching settings into shape. Each corner is individually
solved; the seams are where the time goes.

`confiq` treats the triangle as one problem. Configuration is computed once into an ordinary
typed value; the CLI is just another source feeding that computation; and because the result
is a plain value with no global identity, testing it means constructing values, not mutating
and restoring shared state.

Four solution criteria fall out of the problem, and every capability in this document
should be traceable to at least one of them:

1. **One declaration point.** A value's default lives in the schema and nowhere else.
2. **The CLI folds in without double-declaration.** An existing command contributes
   exactly what the user explicitly set.
3. **Tests construct values.** No mutate-and-restore of shared state.
4. **Every value's origin is visible.** When something is wrong, the resolution says
   which source supplied what.

---

## 2. Design principles

The principles are ranked: an identity, then governing considerations, then supporting
habits in their service. They are judgment guides for arguing specific cases, not
decision rules — everything depends on the situation. Full rationale: ADR 0034.

**The identity:**

1. **Reconciliation comes first.** confiq exists to reconcile config, CLI, and tests
   (§1). The principles below are good habits in service of that; a capability serving
   none of the three corners must earn its place explicitly.

**Governing considerations:**

2. **User experience is the most important factor — weighed by severity, case by case.**
   Writing, debugging, and testing are different user moments; when they conflict, the
   worse the potential failure, the more the failure moment dominates. UX is never an
   excuse for poor development practice.
3. **Legibility: magic is permitted when auditable.** The enemy is invisible coupling —
   an effect with no traceable cause. Deterministic, documented, inspectable convention
   (e.g. name binding validated against the path table, loud on ambiguity) is acceptable;
   hidden priority and ambient mutation are not. Precedence is the list you pass to
   `load()`; provenance (§6.4) is this principle made executable.
4. **Refusal over degradation.** Never silently provide a weaker guarantee than the user
   believes they have. Where a promise cannot be kept, fail loudly at the earliest
   moment — and every refusal names a remediation path in its message (a "no" without a
   "do this instead" is a bug). See §7.2 (async rejection), §8.2 (recursive frozen-schema
   requirement, ADR 0057), §10.2 (binding ambiguity).
5. **Complexity is judged by inherence, not burden.** Complexity inherent to the problem
   (including the language environment) is simply the work, and is paid willingly;
   complexity that is an artifact of representation, false structure, or out-of-problem
   users is what gets refused. Maintenance burden never decides whether a capability
   belongs — at most, capacity sequences when essential work happens. Duplication pain
   is a representation smell: refactor so the duplicates cannot drift, rather than
   deleting the capability. (ADR 0035.)

**Supporting habits:**

6. **The library owns no mutable state.** `load()` returns an instance of the schema you
   declared; there is no ambient `confiq.config` and no library-owned singleton. Where
   ambient state exists (§8.3, §8.4), the application owns it knowingly.
7. **Config is a fact, not a variable.** Immutability's value in the common path is
   reasoning — test determinism, no aliasing surprises; on the live `ConfigHandle` path
   it additionally buys lock-free thread safety (§9.1). The only mutation is opt-in live
   reload.
8. **Schema non-invasion.** confiq never appears in your domain types: no base class, no
   decorator; per-field metadata rides in `Annotated` as additive freight. (Which schema
   _kinds_ are supported is a separate scope question — see §4.1.)
9. **Type safety by default, opt-out on purpose.** The common path is fully typed with no
   `Any` on reads. Every relaxation is an explicit, named choice.
10. **No DSL in the values.** No string interpolation, computed expressions, or object
    instantiation inside config values. Computed values are the job of a _source_.
11. **Boundaries are named contracts.** Multi-value pipeline boundaries get named types;
    domain variants get enums (ADR 0023, ADR 0024) — on legibility merits alone. That
    these forms also map cleanly to Rust is an acknowledged side benefit, not a driver
    (ADR 0021 as amended by ADR 0034).

---

## 3. The configuration value

`load(schema, sources) -> T` returns an instance of the **declared type** — not a library
wrapper, not a forced pydantic value. `isinstance(config, YourType)` holds; the `-> T`
annotation is honest; the type checker sees your exact type.

Because the returned type is the one you declared, `confiq`'s guarantees form an explicit
**gradient** rather than a constant. This is intentional:

| Schema type               | Access    | Mutability          | Secret masking¹ | Rich serialization  |
| ------------------------- | --------- | ------------------- | --------------- | ------------------- |
| `BaseModel(frozen=True)`  | attribute | immutable           | full            | full (`model_dump`) |
| `BaseModel` (default)     | attribute | mutable             | full            | full                |
| `@dataclass(frozen=True)` | attribute | immutable           | full            | via `TypeAdapter`   |
| `@dataclass`              | attribute | mutable             | full            | via `TypeAdapter`   |
| `TypedDict`               | subscript | mutable dict        | full            | already a dict      |
| schemaless                | subscript | read-only `Mapping` | n/a²            | none                |

¹ Secrets are declared using Pydantic's native value-level types (`pydantic.SecretStr`,
`pydantic.SecretBytes`, `pydantic.Secret[T]`), imported directly from `pydantic` (not
re-exported by `confiq`). Because masking lives on the value object rather than a container
`__repr__`, it holds uniformly across `BaseModel`, dataclasses, and `TypedDict` — covering
`repr()`, `str()`, `model_dump()`, `model_dump_json()`, and `dataclasses.asdict()` with zero
monkeypatching. `confiq` also detects `Secret*` annotations automatically to mask values in
`explain()` (§7.5) and prevent leaking raw secret inputs in validation/parser errors. (ADR 0055,
superseding ADR 0033 and ADR 0039.)
² Schemaless mode has no field annotations and therefore no `Secret*` declarations; values appear
as-is.

Three consequences are stated loudly, not buried:

- **The immutability pillar holds only when the schema is frozen.** Frozen pydantic is the
  safe default; a non-frozen dataclass yielding mutable config is a legitimate informed
  choice. The lock-free-read guarantee in §9 applies only to recursively frozen schemas.
- **Richer per-field features are pydantic-strong** and degrade on other schema types.
- **The gradient covers capabilities, not requested guarantees.** A capability the user
  did not ask for may be absent; a guarantee the user _relies on_ (e.g. `ConfigHandle`'s
  frozen-schema contract, §8.2) is honored or refused loudly — never silently dropped
  (§2 principle 4).

The honest pitch: bring any structure; frozen pydantic is where every guarantee is on, and
each step away trades one named guarantee for one named convenience, visibly.

---

## 4. Schemas

### 4.1 Accepted schema types

`BaseModel`, pydantic dataclass, stdlib dataclass, `TypedDict`, and schemaless (`SchemalessConfig`).
No `confiq` base class is required. An existing dataclass or `TypedDict` is accepted without
rewriting it as a pydantic model.

### 4.2 Field annotations

Per-field configuration metadata travels in `Annotated[...]` as a frozen `ConfigField`:

```python
@dataclass(frozen=True)
class ConfigField:
    parser: Callable[[str], Any] | None = None # pre-validation coercion from a raw string
```

There is no `secret`, `cli`, or `env` member: secrets are declared natively with Pydantic's
`SecretStr` / `SecretBytes` / `Secret[T]` (ADR 0055), and both CLI binding and custom env-var
naming live on the _source_, not the schema field. A field never declares where it is read from —
that would make precedence a per-field property invisible in the source list. CLI binding
lives on the CLI parameter (see §10); a custom env-var name is an `EnvSource`/`DotenvSource`
`aliases` entry (§5.4). This is the positional-cascade identity: sources translate their key
space, fields do not bind (ADR 0048). Example schema, with no `confiq` import required for the types themselves:

```python
from pydantic import BaseModel, ConfigDict, SecretStr

class Database(BaseModel):
    model_config = ConfigDict(frozen=True)
    host: str = "localhost"
    port: int = 5432
    password: SecretStr = SecretStr("")

class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)
    database: Database = Database()
    debug: bool = False
```

### 4.3 The `SchemaAdapter`

A `SchemaAdapter` abstracts the two operations the rest of the system needs from a schema:
reading per-field metadata, and validating a mapping into an instance of the declared type.
It is the load-bearing wall behind multi-schema support.

```python
class SchemaAdapter(Protocol[T]):
    def field_annotations(self) -> FieldAnnotations: ...
        # dotted path → immutable tuple of Annotated *extras* for that field (incl. ConfigField).
        # Not the bare type — callers that need the type hold the schema class directly.
        # FieldAnnotations is a TypeAlias for Mapping[str, tuple[object, ...]].
    def validate(self, data: Mapping[str, Any]) -> T: ...
        # validate/coerce the merged mapping into an instance of the declared type.
```

`field_annotations` returns the schema's **path table**: one entry per fixed dotted path
reachable from the root (`"database"`, `"database.host"`, `"database.password"`, …),
with adapters recursing through nested models, dataclasses, and `TypedDict`s. This is
the canonical key space shared by provenance (§6.4), parser application (§6.2 step 6),
secret masking, CLI binding and env/dotenv `aliases` target validation (§6.2 step 4, §10.2),
and error field paths (§13). Recursion covers fixed paths only — elements of `list[Model]` fields and union
branches contribute no per-element paths. (ADR 0026.)

Adapters are resolved through a pluggy hook (`confiq_get_schema_adapter`), so new schema
kinds can be added without touching the core. Each built-in adapter claims only schemas
it is definitively correct for (in particular, the dataclass adapter declines pydantic
dataclasses, which belong to the pydantic adapter), so correctness never depends on call
order; plugins from `ResolutionSpec.plugins` are registered last and therefore — under
pluggy's LIFO call order — win `firstresult` over the built-ins, which is the documented
override guarantee. An unclaimed schema raises `SchemaError`. (ADR 0030.)

### 4.4 Metadata reading is per-adapter

- **pydantic** schemas read `ConfigField` from pydantic's own `FieldInfo.metadata` — the
  same view the validator uses, with no second introspection path and none of the PEP 563 /
  forward-reference fragility that comes from calling `get_type_hints` independently.
- **stdlib dataclass and `TypedDict`** adapters read `Annotated` metadata via
  `get_type_hints(include_extras=True)`, which those types require. The fragility is
  accepted because it is confined to them.

### 4.5 Validation engine

All schema types validate and coerce through pydantic's **`TypeAdapter`**, which natively
handles models, pydantic and stdlib dataclasses, and `TypedDict`s
(`TypeAdapter(schema).validate_python(merged)`). One engine, one set of validation
semantics. There is no per-type bespoke validator and no use of `model_validate` as the
universal path. pydantic is therefore a genuine, mandatory core dependency.

### 4.6 Type safety and the typed-open middle ground

The default is fully typed with no `Any` on reads. The typed-open middle ground — a typed
core plus a permissive extra section — is available via `ConfigDict(extra="allow")` on
pydantic schemas (extras land in `__pydantic_extra__`) and via an explicit
`extra: dict[str, Any]` field on dataclasses and `TypedDict`s. Schemaless mode (§7.4) is the
full opt-out.

---

## 5. Sources and loaders

### 5.1 `Source` / `SyncSource` / `AsyncSource`

A source is _where_ configuration comes from. The protocol hierarchy has three levels:

```python
@runtime_checkable
class Source(Protocol):
    """Read-only base for all configuration sources."""
    @property
    def name(self) -> str: ...                  # for provenance and error messages
    @property
    def profile(self) -> str | None: ...        # default None (see §5.6)

@runtime_checkable
class SyncSource(Source, Protocol):
    """A source that delivers data synchronously."""
    def fetch(self) -> Mapping[str, Any]: ...
```

The members are declared as read-only properties, not plain attributes: sources are
conceptually immutable, and a plain protocol attribute demands settability under strict
type checking — which a concrete source's read-only `name` property would fail. Both
plain class attributes and properties satisfy the property form.

`Source` is the shared base for mixed-source collections; `SyncSource` and `AsyncSource`
(§5.2) each add the matching fetch contract without re-declaring the shared attributes.
Concrete sources satisfy these protocols structurally (defining `name`, `profile: str | None = None`,
and `fetch` / `fetch_async` / `raw_bindings`) without requiring a base class.

The protocol carries no merge-`mode`: precedence is entirely the source list order (§6.1),
and the merge is a single uniform overwrite (§6.3). An earlier `MergeMode.FILL` /
`OVERRIDE` distinction was removed because FILL was position-redundant — the same effect
is expressible by list position — so it earned no permanent second merge mode. (ADR 0036,
retiring ADR 0024.)

### 5.2 `AsyncSource`

Async sources extend `Source` rather than duplicating its attributes:

```python
@runtime_checkable
class AsyncSource(Source, Protocol):
    """A source that delivers data asynchronously."""
    async def fetch_async(self) -> Mapping[str, Any]: ...
```

Sources carry no output generic. The pipeline is "typed at the edges, dynamic in the middle":
`T` lives at `SchemaAdapter` (post-merge); a source-level generic would be erased at the merge
boundary and adds no static guarantees. `ResolutionSpec[T]` keeps `T` cleanly at the schema
level; sources are `Sequence[Source]`, not `Sequence[Source[???]]`. (ADR 0022.)

### 5.3 `Loader`

A loader is _what format_ raw bytes are in. The split (Koanf-style) means a new file format
is one small object and a new backend is another, with no combinatorial explosion.

```python
class Loader(Protocol):
    def parse(self, raw: bytes) -> Mapping[str, Any]: ...
```

### 5.4 Built-in sources and their extras

| Source                                                                | Purpose                                      | Dependency / extra                                                                                                                        |
| --------------------------------------------------------------------- | -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `EnvSource(prefix=None, delimiter="__", *, aliases=...)` / `EnvSource.from_vars(*names)` | environment variables (prefixed and/or explicit aliases; ADR 0065, 0066) | core (stdlib)                                                                                                                             |
| `DotenvSource(path=".env", *, prefix="", delimiter="__", aliases=..., required=False)` / `DotenvSource.from_vars(*names, path=".env")` | `.env` files (`prefix=None` + `aliases` supported; ADR 0066, 0067) | `[dotenv]` (python-dotenv)                                                                                                                |
| `SecretDirSource(path="/run/secrets", *, prefix="", delimiter="__", aliases=..., required=False)` | Docker/Kubernetes file-mounted secrets (ADR 0065) | core (stdlib)                                                                                                                             |
| `FileSource(path, loader=..., *, required=True, storage_options=...)` | local + remote files                         | core for local I/O; `[remote]` (fsspec) for remote URIs — per-backend extras `[s3]`, `[gcs]`, `[adl]` pull the matching fsspec filesystem |
| `MemorySource(mapping)`                                               | immutable in-process data; testing & overrides | core                                                                                                                                      |
| `MutableMemorySource(mapping=None)`                                   | thread-safe mutable in-process source (ADR 0059) | core                                                                                                                                    |
| `ClickSource` / `TyperSource`                                         | consume an existing Click/Typer command      | `[click]` / `[typer]` — `[cli]` installs both (ADR 0054)                                                                                  |
| `ArgparseSource`                                                      | consume an argparse namespace                | core (argparse is stdlib)                                                                                                                 |
| `AwsSecretsManagerSource(secret_id, ...)`                             | AWS Secrets Manager                          | `[aws]` (boto3)                                                                                                                           |
| cloud secret/param stores _(PLANNED)_                                 | GCP/Azure/Vault/Consul + AWS Parameter Store | `[gcp]`, `[azure]`, `[vault]`, `[consul]`                                                                                                 |

Everything above is shipped **except the rows marked _(PLANNED)_**: **AWS Secrets Manager is wired**
(ADR 0053 — the built-in cloud-source pattern; JSON `SecretString` decoded via a reused `Loader`,
`ResourceNotFoundError`→`SourceNotFoundError`, `import_optional`-guarded), but the remaining cloud
stores (GCP/Azure/Vault/Consul + AWS Parameter Store) have no code yet — they land per-backend in a
later stage (their local test stories differ, so each is built and integration-tested on its own).
Remote
`FileSource` **is** wired (ADR 0052) — a remote URI reads via fsspec, reusing the same loader
dispatch as local; `storage_options` passes fsspec backend kwargs (credentials/region/endpoint),
and a URI whose scheme needs an uninstalled backend (`s3://` without `[s3]`) raises the
`pip install confiq[s3]` hint. A missing required remote object raises `SourceNotFoundError` just
like a local one. (Local + remote files, loaders, CLI, and the `aliases` machinery are fully
implemented.)

Loaders: JSON (core), YAML (`[yaml]`), TOML (stdlib `tomllib` on 3.11+, `[toml]` otherwise).

`EnvSource`, `DotenvSource`, and `SecretDirSource` share the same flat key-value shape (differing
only in input — `os.environ`, a parsed `.env` file, or a directory of secret files) and one
flat→nested translation (`prefix`, `delimiter="__"`, and `aliases`, ADR 0048, 0065). To prevent accidental ingestion of ambient host environment variables, `EnvSource` forbids
`prefix=""` and defaults `prefix=None` for explicit aliases-only selection (`EnvSource(aliases=...)`
or `EnvSource.from_vars("DATABASE_URL", "PORT")`, `name == "env:aliases"`); `EnvSource` stays
strictly bound to `os.environ` without an in-memory override parameter. `DotenvSource` and
`SecretDirSource` default `prefix=""` because their file or directory is application-owned, and
both also accept `prefix=None` with `aliases` (plus `DotenvSource.from_vars(*names, path=".env")`)
for shared `.env` files or secret mounts (ADR 0065,
0066, 0067). Because these sources append `delimiter` after a non-empty `prefix` automatically
(`EnvSource("APP")` matches `APP__DATABASE__HOST`), passing a non-empty `prefix` that ends with
delimiter characters (such as `EnvSource("APP_")`) emits a `UserWarning` pointing to the intended
prefix (ADR 0064). `aliases` maps a dotted config path to the external name that fills it —
`aliases={"database.url": "DATABASE_URL"}` reads `$DATABASE_URL` and places it at `database.url`,
excluding the aliased key from the convention scan and overriding any prefix-matched key at the
same path (ADR 0048, 0065). Alias _targets_ are validated against the schema path table when a
schema is present (§6.2 step 4), so a typo fails loudly — and when a key/value swap looks likely
(`{"DATABASE_URL": "database.url"}`), `UnknownBindTargetError` includes a swap remediation hint
(ADR 0064). In schemaless mode (`SchemalessConfig`), there is no path table so target validation is
skipped. (Structured sources — `FileSource`, `MemorySource` — already speak config paths and take
no aliases.)

### 5.5 `required`: source presence

A source's backing input may be absent (a config file that does not exist, a `.env` that
was never written). That "absent" case is a first-class condition, distinct from "present
but malformed" (§5.7). Sources for which absence is meaningful carry a `required: bool`
kwarg; absence of a required source raises `SourceNotFoundError` (a `SourceError`
subclass, §13), and absence of a non-required one contributes `{}`:

- `FileSource(path, *, required=True)` — strict by default; naming a file you do not have
  is almost always a mistake, so a missing file raises. `required=False` → `{}`.
- `DotenvSource(path=".env", *, required=False)` — lenient by default; a missing `.env` is
  the common case. `required=True` → raises.
- `SecretDirSource(path="/run/secrets", *, required=False)` — lenient by default so local dev
  without mounted secrets contributes `{}`. `required=True` → raises `SourceNotFoundError` (ADR 0065).
- `MemorySource` and `EnvSource` carry no flag: an in-process mapping is always present,
  and an env prefix matching nothing is legitimately `{}`, never an error.

Presence is per-source, not a protocol member — only the sources above can be absent, so
the flag stays off the `Source` protocol (§5.1). (ADR 0040.)

### 5.6 `profile`

A source may carry a `profile` tag. Untagged sources (`profile=None`) always participate; a
source tagged with a profile (such as `profile="prod"`) participates only when that exact profile
is selected (calling `load(..., profile=None)` drops all profile-tagged sources before fetching,
ADR 0015). Nothing is auto-discovered; the user composes the list and names the
profile explicitly. Profiles are sugar over the explicit list, not a new precedence
mechanism — the same outcome is expressible by composing different lists.

### 5.7 Malformed input and the loader/source error contract

Distinct from absence (§5.5), an input that is present but broken fails loudly, and the
failure names its source (§2 legibility; §6.4 provenance):

- **The loader raises; the source wraps.** A `Loader.parse` surfaces the format library's
  own error on malformed bytes (`json.JSONDecodeError`, `tomllib.TOMLDecodeError`,
  `yaml.YAMLError`), and rejects a non-mapping top level (a bare list or scalar) with a
  `ValueError`. The owning source catches loader and I/O errors and re-raises
  `SourceError(name, …) from <original>`, so the message names the file and the cause
  chains. A `SourceNotFoundError` and the missing-extra `ImportError` below are _not_
  wrapped — they pass through as themselves.
- **Empty is not malformed.** An empty or whitespace-only file parses to `{}` (YAML's
  `None` result is normalised to `{}`), because "this file supplies nothing" is a valid
  contribution, not an error.
- **A missing optional dependency is a stdlib `ImportError`** naming the extra
  (`pip install confiq[yaml]`), raised at the point the loader/source needs it — an
  install-time programmer error, deliberately not dressed up as a data error. A shared
  `import_optional(name, extra=…)` helper produces these. (ADR 0006, ADR 0041.)

---

## 6. Composition and resolution

### 6.1 Precedence

Precedence is the source list, lowest first. The list is the complete precedence
specification. Higher-index sources win on collision.

### 6.2 The resolver algorithm

Given a `ResolutionSpec` (`schema`, `sources`, `profile`, `plugins`):

1. **Profile filter.** Drop any source whose `profile` is set and does not equal the
   requested `profile` (when `profile` is `None`, all profile-tagged sources are dropped and
   only untagged sources participate; ADR 0015).
2. **Fetch.** Drive each remaining source in order, pairing each source with its output so the
   bind step can detect the _producing_ source, not just its name. A normal source's `fetch()`
   (or `fetch_async()`) returns a config-path-shaped `Mapping[str, Any]`. File-backed sources
   read bytes (stdlib for local paths, fsspec for remote) through their `Loader`. Env/dotenv
   sources translate their flat key space to config paths **source-side** (prefix + delimiter
   convention, plus any `aliases`, §5.4). A **binding source** (the CLI sources) instead
   surfaces _raw parameter names + binding markers_ via `raw_bindings()` — its config paths
   depend on the schema, so no data is produced here (ADR 0027, 0032).
3. **Adapter.** Resolve the `SchemaAdapter` for the schema type via the pluggy hook
   (`SchemalessConfig` selects `SchemalessAdapter`, ADR 0062). This moves ahead of merge because the
   next step needs the path table, and the adapter depends only on `schema` + `plugins`
   (ADR 0049).
4. **Bind.** Read `field_annotations` (the path table). Rewrite each binding source's raw names
   into config-path shape: an explicit `ConfigBind` marker wins; otherwise the name↔path
   convention (§10.2) binds against the leaf paths (ambiguity → `SchemaError`, no match →
   non-participating). Validate any source-side `aliases` _targets_ against the path table
   here too when a typed schema is present (a bad target → `SchemaError`; skipped for
   `SchemalessConfig` so schemaless debugging accepts production sources). A bound entry becomes config-path-shaped
   like any other before merge, so its leaves collide correctly and provenance names the
   binding source (ADR 0049, 0027, 0048, 0058).
5. **Merge.** Deep-merge the resulting entries low → high: later wins, uniformly. Lists
   are replaced, not concatenated, and a type conflict (scalar over map, or vice versa)
   replaces wholesale rather than raising — validation (step 7) is the sole refusal locus
   for a genuinely wrong shape. A parallel `Provenance` map (`Mapping[str, str]`: dotted
   field path → source name) records the winning source name per leaf, alongside the
   ordered override trail of lower-precedence shadowed sources per leaf (`shadowed`). The
   step produces a `ResolvedSnapshot(merged, provenance, shadowed)`. (ADR 0037, 0056.)
6. **Coerce.** Apply each field's `ConfigField.parser` to raw string values before validation;
   a raising parser folds into `ConfigValidationError` with the field path + provenance
   (ADR 0045).
7. **Validate.** `adapter.validate(merged)` constructs the typed value. On failure, raise
   `ConfigValidationError` carrying the field path and the provenance (which source supplied
   the offending value) in the human-readable message, without leaking raw values on secret
   paths (ADR 0055).
8. **Return** the value; the `ResolvedSnapshot` is retained at the color-agnostic seam and
   projected into `Explanation[T]` by `explain()` / `explain_async()` (§7.5, ADR 0043, 0056).

### 6.3 Merge semantics

Deep-merge, list-replacement, uniform overwrite. List-replacement is deliberate and legible:
a higher source's list replaces a lower one's rather than accumulating, so "reset this list"
is expressible. `None` from a higher source is data — it overwrites a lower non-`None` value
(unset is modelled at the source: env/CLI omit the key, they do not send `None`). A
type conflict overwrites wholesale and the merge never raises on structure; the merge stays
schema-agnostic, and a wrong shape is caught at validation, which can name the field and its
winning source. (ADR 0037.)

### 6.4 Provenance

Provenance is tracked during the merge **and surfaced on both failure and success**: a validation
or missing-field error names the source responsible, and `explain()` / `explain_async()` (§7.5)
exposes the winning source, any shadowed lower-precedence sources, and schema defaults for every
leaf (ADR 0056).

### 6.5 Named pipeline boundary types

Multi-value boundaries in the resolver pipeline are named when their fields constitute a
contract. Single-value intermediates remain plain types. (ADR 0023.)

| Name               | Kind             | Fields / alias target                                                                               | Purpose                                                                                                                                                                                                                         |
| ------------------ | ---------------- | --------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ContributedEntry` | frozen dataclass | `source: Source`, `data: Mapping[str, Any] \| None`                                                 | Unit passed from fetch step to the bind step; carries the _source_ (not just its name) so the bind step can detect binding sources. `data` is `None` for a binding source, whose contribution the bind step computes (ADR 0049) |
| `FetchedEntry`     | frozen dataclass | `name: str`, `data: Mapping[str, Any]`                                                              | Config-path-shaped unit passed from the bind step to merge; a binding source's rewritten entry and a normal source's data are indistinguishable here                                                                            |
| `RawBinding`       | frozen dataclass | `name: str`, `value: object`, `bind: ConfigBind \| None`                                            | One explicitly-set CLI parameter surfaced by a `BindingSource.raw_bindings()` for the bind step (ADR 0027, 0032)                                                                                                                |
| `ResolvedSnapshot` | frozen dataclass | `merged: Mapping[str, Any]`, `provenance: Provenance`, `shadowed: Mapping[str, tuple[str, ...]]`    | Output of the merge step, including per-leaf winning source and shadowed override trail (ADR 0056)                                                                                                                              |
| `FieldOrigin`      | frozen dataclass | `path: str`, `value: object`, `source: str \| None`, `shadowed: tuple[str, ...]`, `is_secret: bool` | One leaf entry in an `Explanation[T]` (ADR 0056)                                                                                                                                                                                |
| `Explanation[T]`   | frozen dataclass | `value: T`, `entries: tuple[FieldOrigin, ...]`                                                      | Return type of `explain()` / `explain_async()`, with human-readable `__str__` and exact-path keyed lookup (`report["path"]`, `.get()`, `in`; ADR 0056, 0065)                                 |
| `Provenance`       | `TypeAlias`      | `Mapping[str, str]`                                                                                 | Dotted field path → winning source name                                                                                                                                                                                         |
| `FieldAnnotations` | `TypeAlias`      | `Mapping[str, tuple[object, ...]]`                                                                  | Return type of `SchemaAdapter.field_annotations`; keyed by dotted field path (the path table, ADR 0026, 0068)                                                                                                                       |
| `Plugins`          | `TypeAlias`      | `tuple[object, ...]`                                                                                | Ordered immutable sequence of pluggy plugins in `ResolutionSpec`                                                                                                                                                                |

---

## 7. Loading API

### 7.1 The resolution spec

Everything that determines a load — the schema, the ordered sources, the selected profile,
and any plugins — is bundled into one immutable value:

```python
@dataclass(frozen=True)
class ResolutionSpec(Generic[T]):
    schema: type[T]                              # SchemalessConfig for schemaless resolution (ADR 0062)
    sources: Sequence[Source]
    profile: str | None = None
    plugins: Plugins = ()                        # custom sources / adapters / transforms
    def with_sources(self, *extra_sources: Source) -> ResolutionSpec[T]: ...  # append sources at highest precedence (ADR 0059)
    def with_overrides(self, overrides: Mapping[str, Any]) -> ResolutionSpec[T]: ...  # append a highest-precedence MemorySource of overrides; supports top-level dotted shorthand (ADR 0060, 0064)
    def load(self) -> T: ...                     # sync resolution (ADR 0061)
    async def load_async(self) -> T: ...         # async resolution (ADR 0061)
    def explain(self) -> Explanation[T]: ...     # sync resolution with provenance (ADR 0056, 0061)
    async def explain_async(self) -> Explanation[T]: ...  # async resolution with provenance (ADR 0056, 0061)

    @staticmethod
    def schemaless(sources: Sequence[Source], *,
                   profile: str | None = None,
                   plugins: Plugins = ()) -> ResolutionSpec[SchemalessConfig]: ...
```

`ResolutionSpec` is a standard frozen dataclass whose `schema` is always a `type[T]` (passing
`None` raises `TypeError` pointing to `SchemalessConfig` and `ResolutionSpec.schemaless()`, ADR
0062). Both `ResolutionSpec(SchemalessConfig, sources)` and `ResolutionSpec.schemaless(sources)`
produce a `ResolutionSpec[SchemalessConfig]`, and `dataclasses.replace()` works on every spec.

`spec.load()` / `spec.load_async()`, `load()` (§7.2), `LazyConfig.from_spec(spec)` (§8.4), and
`ConfigHandle(spec)` (§8.2) all run through `ResolutionSpec`, so they cannot drift: a handle is
exactly "hold this spec and re-run it." Plugins live here, not on the handle, because they
describe _how to resolve_, not the reload lifecycle — and they therefore persist across a
handle's reloads for free, because the spec persists.

### 7.2 `load` (synchronous)

```python
def load(schema: type[T], sources: Sequence[SyncCapableSource], *,   # SyncCapableSource = SyncSource | BindingSource
         profile: str | None = None, plugins: Plugins = ()) -> T: ...
```

The sync convenience entry points accept `Sequence[SyncCapableSource]` (`SyncSource | BindingSource`,
exported from `confiq` and `confiq.source`, ADR 0065) rather than `Sequence[SyncSource]`, so the
eager-snapshot CLI sources (which are `BindingSource`s, not `SyncSource`s) type-check into `load()`
while an `AsyncSource` stays a static type error.
Pass `SchemalessConfig` for untyped resolution (`load(SchemalessConfig, sources)`), or call
`spec.load()`, `spec.with_overrides(overrides).load()`, or
`ResolutionSpec.schemaless(sources, ...).load()` for prebuilt or composed specs (ADR 0060, 0061,
0062).

`load()` builds a `ResolutionSpec` internally; both `load(schema, sources, ...)` and `spec.load()`
run the same resolver (§6.2). Sync loading accepts only synchronous participating sources (profile-excluded
sources are dropped before sync validation; statically typed mixed `Sequence[Source]` lists with
profile-scoped `AsyncSource`s route through `ResolutionSpec(...).load()`, ADR 0067). Handed a participating
`AsyncSource`, it raises `AsyncRequiredError` directing the caller to `load_async()`. There is no
`ThreadPoolExecutor` + `asyncio.run()` bridge — that approach is explicitly rejected for its
event-loop and `ContextVar`-propagation hazards.

### 7.3 `load_async`

```python
async def load_async(schema: type[T], sources: Sequence[Source], *,
                     profile: str | None = None, plugins: Plugins = ()) -> T: ...
```

Drives `AsyncSource`s natively (gathered on the running loop) and sync sources inline. For a
prebuilt spec, call `await spec.load_async()` (ADR 0061, 0062).

### 7.4 Schemaless

`load(SchemalessConfig, sources)` (or `ResolutionSpec.schemaless(sources).load()`) returns a
`SchemalessConfig` — a read-only `Mapping` supporting `config["a"]["b"]` subscript access (ADR
0062). No types, no validation, no nesting guarantees beyond the merged structure.

### 7.5 `explain` and `explain_async`

Success-path resolution observability mirrors `load()` and `load_async()` (convenience functions
plus `spec.explain()` / `await spec.explain_async()`, including `SchemalessConfig`), running
as thin shells over the same color-agnostic `_resolve_from_fetched` seam (ADR 0043, 0056, 0061,
0062):

```python
def explain(schema: type[T], sources: Sequence[SyncCapableSource], *,
            profile: str | None = None, plugins: Plugins = ()) -> Explanation[T]: ...
```

`explain_async()` carries the matching signature accepting `Sequence[Source]`.

Both return a frozen `Explanation[T]` holding the validated `value: T` alongside sorted
`entries: tuple[FieldOrigin, ...]` — one per resolved leaf, recording its `path`, masked
`value`, winning `source` (`None` / `<default>` for schema defaults), `shadowed` lower-precedence
sources in cascade order, and `is_secret`. `Explanation` also supports O(1) lookup by exact
`FieldOrigin.path` (`report["database.host"]`, `report.get("database.host")`, `"database.host" in report`),
including literal dotted keys inside mapping fields (ADR 0065). Any field annotated with a Pydantic `Secret*` type is
automatically masked (`"**********"`) in `FieldOrigin.value` and `str(explanation)` (ADR 0055,
0056). Validation matches `load()` (invalid config raises `ConfigValidationError` /
`MissingConfigError` with provenance; `explain(SchemalessConfig, sources)` provides the untyped
debugging view).

---

## 8. Configuration lifecycle: value vs handle

### 8.1 The default

Call `load()`, receive a value, use it. This covers the overwhelming majority of cases and
is what makes testing trivial.

### 8.2 `ConfigHandle`

For applications that must pick up configuration changes at runtime, `ConfigHandle[T]` is the
explicit opt-in. It holds a `ResolutionSpec`, recomputes it on `reload()`, swaps the current
snapshot atomically, and notifies subscribers. It ships in the `[reload]` extra (§12.4), so
the load-once majority — and the core itself — carry none of its machinery.

```python
class ConfigHandle(Generic[T]):
    def __init__(self, spec: ResolutionSpec[T]) -> None: ...
        # sync initial load; rejects a non-frozen schema (recursively) or AsyncSource — see below

    @classmethod
    async def create_async(cls, spec: ResolutionSpec[T]) -> ConfigHandle[T]: ...
        # async initial load via spec.load_async(); required for specs with AsyncSources (ADR 0057, 0061)

    @property
    def current(self) -> T: ...                            # property (§14.1 #1, resolved)

    def reload(self) -> T: ...                             # returns the new snapshot (ADR 0051)
    async def reload_async(self) -> T: ...                 # async reload ships (ADR 0050)

    def on_reload(self, subscriber: Callable[[T, T], Any], *, weak: bool = False) -> Callable[[], None]: ...
        # subscriber receives (old, new); strong by default, weak=True opts into GC cleanup (ADR 0063)
```

A handle is constructed from a spec (`ConfigHandle(ResolutionSpec(Settings, sources=[...]))` for
sync specs, or `await ConfigHandle.create_async(spec)` for specs containing `AsyncSource`s or
non-blocking startup inside an event loop, ADR 0057), so it shares the resolution surface with
`load()` / `load_async()` and cannot drift from them.

- **A handle requires a recursively frozen schema.** Its lock-free read guarantee (§9.1) depends
  on snapshots being immutable, so construction validates both the root schema and every reachable
  nested schema struct (`BaseModel`, Pydantic dataclass, stdlib `@dataclass`, rejecting nested
  `TypedDict`s as well as non-frozen models/dataclasses and schemaless specs) with a `SchemaError`
  naming the offending path and remediation (ADR 0051, amended by ADR 0057). Ordinary collection
  fields (`list`, `dict`, `set`) remain permitted — Python's shallow-container mutability is
  documented as a caller discipline rather than banned outright. Plain `load()` still accepts
  non-frozen schemas per the §3 gradient; only the _live, shared_ path is constrained.
- **No `loop` parameter and no per-handle plugin registry.** Plugins come from the spec
  (§7.1) and persist across reloads because the spec persists. `reload()`/`reload_async()`
  return the freshly-computed snapshot (ADR 0051). Async subscribers are driven by
  `reload_async()`; a live async subscriber makes sync `reload()` refuse with `AsyncRequiredError`
  pointing to `reload_async()` (registering one commits the handle to the async path) rather than
  silently skipping it — the dispatch conditions only on facts knowable at each call site
  (ADR 0051, amended by ADR 0066). Likewise, calling sync `reload()` on a handle created via
  `create_async()` whose spec includes a participating `AsyncSource` refuses with `AsyncRequiredError` and
  points to `reload_async()` (ADR 0057, 0066, 0067). There is no
  scheduling of async subscribers from sync `reload()` (§9.3).

### 8.3 Ambient access (user-owned)

`confiq` never owns a global, but an application may build its own. Two cases decide the shape:

- If config draws on **no runtime-derived source** (env and files only), an eager module-level
  value works directly:
  ```python
  # myapp/config.py
  settings = load(Settings, sources=[EnvSource("APP"), FileSource("config.toml")])
  ```
- If config draws on the **CLI**, the value cannot exist at import time (the CLI is not parsed
  until a command runs), so the singleton is _initialized in the entry point_ — typically the
  app callback, once for the whole command tree (§10.5):
  ```python
  # myapp/config.py
  _settings: Settings | None = None
  def init_settings(*, cli: SyncCapableSource | None = None) -> Settings:
      global _settings
      _settings = settings_spec(cli=cli).load(); return _settings
  def settings() -> Settings:
      if _settings is None: raise RuntimeError("call init_settings() in your entry point")
      return _settings
  ```
  This keeps immutability (each value is frozen) and is type-honest, at the cost of an accessor
  call (`settings()`) rather than a bare name. The holder is the user's; it is not
  `ConfigHandle` and carries none of its reload machinery.

### 8.4 Ambient access via `LazyConfig` (the proxy option)

For applications that want a literal `from myapp.config import config` bare name that still
reflects CLI overrides, `confiq` offers an opt-in lazy proxy. It is the only construct that
places a `confiq` object on the read path (§2 principle 6, the library owns no mutable
state), and is deliberately marked as such.

The singleton is one object — **`LazyConfig[T]`**, a lifecycle handle and a sibling to
`ConfigHandle` (§8.2). It exposes the read surface and the lifecycle controls as named members,
so nothing is returned as a tuple:

```python
class LazyConfig(Generic[T]):
    def __init__(self, schema: type[T], sources: Sequence[SyncCapableSource] = (), *,
                 profile: str | None = None, plugins: Plugins = ()) -> None: ...
    @classmethod
    def from_spec(cls, spec: ResolutionSpec[T]) -> LazyConfig[T]: ...

    @property
    def value(self) -> T: ...                                          # the proxy, typed as the schema
    def bind(self, *extra_sources: SyncCapableSource) -> None: ...     # resolve base spec + runtime sources
    def bind_spec(self, spec: ResolutionSpec[T]) -> None: ...          # resolve an explicit one-off spec
    def bind_value(self, value: T) -> None: ...                        # bind directly to a value (no I/O)
    def override(self, data: Mapping[str, Any]) -> OverrideScope: ...  # sync+async per-handle stacked overlay (ADR 0063)
    def bound_to(self, target: T | ResolutionSpec[T]) -> ContextManager[None]: ...  # scoped bind + restore
    def reset(self) -> None: ...                                       # clear bound state
    @property
    def bound(self) -> bool: ...
```

`bind`/`bind_spec`/`bind_value`/`override`/`bound_to`/`reset`/`bound` live on the handle, not on the proxy, on purpose: `value` forwards every
attribute to the wrapped config, so a `bind` method on _it_ would shadow a schema field named
`bind` (a plausible field). Putting control on the handle keeps a clean, well-named surface with
no shadowing and no invented dunder.

```python
# myapp/config.py
from confiq import EnvSource, FileSource, LazyConfig

config_handle = LazyConfig(
    Settings,
    sources=[FileSource("config.toml", required=False), EnvSource("MYAPP")],
)
config = config_handle.value                # the proxy, typed Settings, for everyday imports
```

```python
# myapp/__main__.py
from myapp.config import config_handle

@app.callback()
def _bootstrap(database_host: Annotated[str | None, typer.Option()] = None):
    config_handle.bind(TyperSource())       # append CLI source and resolve once, post-parse (§10.5)
```

```python
# anywhere
from myapp.config import config
host = config.database.host                 # type-checked at use sites; CLI-aware after binding
```

`LazyConfig` accepts `(schema, sources=(), *, profile, plugins)` directly (no `build_spec` wrapper
function required, and `sources` is optional when binding exclusively via `bind_spec()` or `bound_to()`) or `LazyConfig.from_spec(spec)` for a prebuilt spec, and refuses `SchemalessConfig`
and `TypedDict` upfront with `SchemaError` (ADR 0059, 0061, 0062). Because it is generic in `T`, `value` — and the re-exported `config`
— is typed as the schema with no manual `cast`. `config_handle.value` returns the same stable proxy
on every call; you grab it once, import it everywhere, and binding/override changes happen inside it.

**Resolution is override-aware, not cache-only.** On each access the proxy first checks this
handle's active `override()` `ContextVar` (§11, ADR 0063); if an override is in scope it overlays
it, otherwise it returns the base value set by `bind(...)`. The overlay is a **snapshot
overlay**: the override mapping (accepting nested dicts or top-level dotted shorthand, ADR 0064) is
deep-merged (§6.3 semantics; use `bound_to()` to replace a mapping wholesale) over the base value's
mapping form, coerced through any `ConfigField` parsers on overridden string leaves, and validated
through the spec's adapter into a fresh `T`, validated eagerly on `__enter__` when bound (deferred
when entered unbound) and cached per override frame (ADR 0066) — so nested access (`config.database.host`)
sees overrides, nested `override()` blocks stack cleanly, every read stays typed as the schema,
and an override that violates the schema fails validation loudly instead of leaking an unvalidated
value. First-hop attribute substitution is explicitly rejected (it cannot see past the first
attribute hop). Because each `LazyConfig` owns its own `ContextVar`, overrides stay isolated per
handle and never affect `load()` or sibling handles. (ADR 0031, amended by ADR 0063.)

What the proxy keeps and what it costs:

- **Keeps:** immutability of the resolved value (the base is frozen); static type safety at use
  sites (`config` is typed as the schema everywhere — `LazyConfig`'s generic return removes the
  earlier manual `cast`).
- **Costs:** (1) reads can raise before `bind()` runs — mitigated by binding in the app callback,
  after which reads do not raise; (2) a discipline of not dereferencing `config` at literal
  import time (the proxy raises a clear "not bound" error if violated, rather than returning
  pre-CLI values; raises `UnboundConfigError(AttributeError, ConfiqError)`, ADR 0065); (3) it is a proxy, so `isinstance` works (via `__class__` forwarding) but
  identity edges are imperfect; (4) the §9.1 single-atomic-read property does not hold on the
  proxy path — each access is a `ContextVar` check plus the base read (cheap, and a no-op when no
  override is active, i.e. normal production).

  The proxy contract, stated precisely (it is a read-_through_ handle, not a value):

  - `isinstance(config, Settings)` is `True`; but `type(config) is Settings` is `False`, and
    `==`/`hash` are the proxy's own identity — compare `config.field`, not `config` itself.
  - The proxy is **read-only** (`config.x = v` raises `AttributeError`) and **not copyable**
    (`copy`/`deepcopy` raise `TypeError` — copy `config_handle.value`'s target instead).
  - A direct attribute read on an **unbound** proxy raises `UnboundConfigError(AttributeError, ConfiqError)`
    naming the `bind()` fix (ADR 0065). Inheriting `ConfiqError` keeps all runtime errors under
    confiq's exception hierarchy, while inheriting `AttributeError` ensures `hasattr(config, x)`
    and `getattr(config, x, default)` degrade normally rather than crashing third-party code.

If you would rather the control be discoverable _through_ the proxy than via a separate handle
name, the collision-safe form is a single reserved attribute, `config.__confiq__.bind(...)` —
the dunder namespace cannot clash with a schema field. The handle above is preferred for its
cleaner surface.

The value and accessor forms (§8.1, §8.3) remain the recommended, maximally-testable defaults;
`LazyConfig` is the ergonomic option carrying the named costs above.

---

## 9. Concurrency and async model

### 9.1 Lock-free reads

A `ConfigHandle` requires a recursively frozen schema (§8.2, ADR 0057), so its current snapshot
and nested config structs are immutable and `current` is a single atomic attribute read under
CPython — no torn-read hazard, no lock. Thread safety is a property of immutability, not of a
locking discipline. (As with Python's `frozen=True` generally, ordinary collection fields such as
`list` or `dict` are not deep-frozen; callers must not mutate container fields on `handle.current`
in place. Plain `load()` may return a mutable value per the §3 gradient, since that value has no
shared identity to protect; the live, shared path is the one held to frozenness.)

### 9.2 Reload is copy-on-write

`reload()` recomputes a fresh snapshot off to the side, then takes a short write lock only to
swap the reference. A `ReentrancyGuard` fast-fails if a reload triggers a reload. All
concurrency cost lives here, in the opt-in path — never in the common `load()` case.

### 9.3 Notifications

`on_reload` is backed by a **blinker** signal for documented connect/disconnect semantics rather
than a bespoke callback list. (blinker is pulled in by the `[reload]` extra, not the core.)
By default `on_reload(subscriber, *, weak=False)` holds a **strong** reference to `subscriber`
(ADR 0063) so lambdas and local closures do not vanish on garbage collection if the caller
discards the returned disconnect callable. Callers that want blinker's weak-reference auto-cleanup
(for example, bound methods on short-lived observers) opt in explicitly via `weak=True`; in weak
mode, the returned disconnect callable holds only a weak reference (`WeakMethod` or `weakref.ref`)
so retaining `disconnect` does not prevent garbage collection of `subscriber`. When
`weak=True` is active, a _collected_ subscriber silently stops firing — a _dead_ observer
vanishing, distinct from _skipping a live_ subscriber, which the sync-`reload()`-with-an-
async-subscriber path refuses loudly rather than silently skips (ADR 0051).

Subscribers may be sync or async, but each kind is tied to the matching reload entry point —
there is no cross-scheduling and no stored event-loop reference. `reload()` performs the swap,
releases the lock, then runs sync subscribers **inline in the caller's thread**; reload is not
a hot path, so no daemon thread is needed. `reload_async()` performs the swap and then awaits
async subscribers (gathered) on the running loop, running any sync subscribers inline. An async subscriber registered on a handle that is only ever driven by sync `reload()` raises
`AsyncRequiredError(ConfiqError)` rather than silently skipping or spinning a background loop
(ADR 0066, 0067; if a sync-registered wrapper such as a `lambda` returns an awaitable during sync
`reload()`, the coroutine is closed and `AsyncRequiredError` notes that the snapshot already
swapped). No subscriber may call `reload()` synchronously (the `ReentrancyGuard` fast-fails with
`RuntimeError`). Duplicate registrations deduplicate by subscriber identity (blinker set semantics),
and each returned disconnect callable is one-shot (releasing its captured signal and subscriber
references on disconnect and ignoring repeat calls so spent handles cannot unsubscribe later
re-registrations, ADR 0067).

### 9.4 Async entry points

Async is a clean second entry point, not a colored twin of every method. `SyncSource` and
`AsyncSource` share the read-only base `Source`; `load`/`explain`/`ConfigHandle(spec)`/`reload`
accept `Sequence[SyncCapableSource]` (`SyncSource | BindingSource` — the synchronously-drivable
sources); `load_async`/`explain_async`/`ConfigHandle.create_async(spec)`/`reload_async` accept
`Sequence[Source]` (the shared base, covering both sync and async sources). Sync entry points reject participating async sources with `AsyncRequiredError(ConfiqError)` rather than bridging them (ADR 0066, 0067).

Implementation requirement: the resolver pipeline (§6.2) is **color-agnostic except at
the fetch step** — profile filtering, adapter resolution, bind, merge, provenance, coercion,
validation, and explanation projection are the same functions on both paths, and the entry points
are thin shells over them. Hand-maintained sync/async twins that can drift are accidental
complexity of the representation, not of async support (ADR 0035); Python's two calling
colors are the environment's essential complexity, accepted rather than litigated.

---

## 10. CLI integration

### 10.1 Philosophy

`confiq` is strictly a **consumer** of whichever CLI framework the application already uses —
Typer, Click, or argparse. It never owns or generates commands or CLI options (an earlier
Click-only `options_from()` generator was retired in ADR 0058). This keeps integration
seamless, avoids generating flags for secret fields, and keeps each framework's full option
surface out of `confiq`'s maintenance burden. The CLI is just another source, slotted into the
precedence list at the position the application chooses (typically highest).

### 10.2 Consumer path

The application writes its command as normal. `confiq` reads only the parameters the user
**explicitly set** and folds them in as a source. Two rules make this painless:

- **Defaults live only in the schema.** Consumer-path CLI options omit their defaults (or use
  an unset sentinel), so a value is never declared in two places.
- **Convention binding.** A parameter maps to its config path by its exact
  underscore-joined name, validated against the schema's path table (§4.3): a leaf matches
  when `leaf.replace(".", "_") == param_name`. Exactly one match binds (`database_host` ↔
  `database.host`); more than one is a `SchemaError` naming the candidates; zero matches means
  the parameter is an ordinary CLI flag and does not participate. An explicit
  `ConfigBind("database.host")` annotation (Typer/Click) — or a `bind_map={...}` dict entry
  (argparse) — is needed when the CLI name and the config path genuinely diverge (abbreviations
  like `db_host`), and `ConfigBind(None)` opts a matching parameter out. (ADR 0027, superseding
  ADR 0011's opt-in model; amended by ADR 0058.)

```python
@app.command()
def main(
    database_host: Annotated[str | None, typer.Option()] = None,      # convention-bound to database.host
    log_level: Annotated[str | None, typer.Option(), ConfigBind("logging.level")] = None,  # diverges: explicit bind
) -> None:
    settings = load(Settings, sources=[
        EnvSource(prefix="APP"),
        TyperSource(),            # highest precedence; contributes only explicitly-set options
    ])
```

### 10.3 Explicit-set detection and context acquisition

- **Click/Typer:** use `Context.get_parameter_source()` to distinguish a user-supplied value
  from a framework default.
- **argparse:** prefer sentinel defaults — arguments declared with `default=argparse.SUPPRESS`
  are simply absent from the namespace when unspecified, which is unambiguous. Comparing
  against `parser.get_default()` is the degraded fallback (it cannot tell a user-supplied
  value that equals the default).

`ClickSource` and `TyperSource` are **sibling classes** (neither subclasses the other,
ADR 0058) sharing a private `_command_context` snapshot helper (`CommandContext` protocol +
`capture_bindings()`). Both capture the active command `Context` and any enclosing parent group
or callback contexts **eagerly at construction** (root-to-leaf, so subcommand options override
parent group options on collision): the explicitly-set parameters, their values, and their
`ConfigBind` markers are read into an immutable snapshot, and no `Context` reference survives
`__init__`. `raw_bindings()` is a pure replay of that snapshot, so a CLI source held in a
`ResolutionSpec` behaves deterministically under `ConfigHandle.reload()` — files and env re-read;
the CLI layer replays the invocation, which has not changed. (ADR 0032, amended by ADR 0054 and
ADR 0058.)

Both sources support two ways to supply the context:

- **Ambient (default):** `ClickSource()` reads `click.get_current_context()`. `TyperSource()`
  reads Typer's own vendored `typer._click.globals` stack on typer ≥ 0.26 and falls back to
  `click.globals` only when `typer._click` is absent (typer < 0.26, ADR 0054). This grab is
  the library's one documented use of ambient state, confined to the constructor call inside a
  running command.
- **Explicit (`context=ctx`):** `ClickSource(context=ctx)` / `TyperSource(context=ctx)`
  bypasses ambient acquisition and snapshots the passed `CommandContext` directly (no reference
  retained). For Typer users who want zero reliance on private `typer._click` internals, passing
  Typer's public `ctx: typer.Context` is a first-class, version-independent path (ADR 0054,
  0058).

### 10.4 Framework support summary

| Framework | Source                    | Explicit-set detection                                                     | Explicit binding channel                      |
| --------- | ------------------------- | -------------------------------------------------------------------------- | --------------------------------------------- |
| Click     | `ClickSource` (`[click]`) | `Context.get_parameter_source()`                                           | `Annotated[..., ConfigBind(...)]` on callback |
| Typer     | `TyperSource` (`[typer]`) | `Context.get_parameter_source()`                                           | `Annotated[..., ConfigBind(...)]` on callback |
| argparse  | `ArgparseSource` (core)   | `default=argparse.SUPPRESS` (preferred) or `parser.get_default()` fallback | `bind_map={"arg": "dotted.path"}`             |

### 10.5 Bootstrapping ambient config in the app callback

When the CLI is a source, ambient config (§8.3, §8.4) is established **once** in the Typer/Click
app callback, which runs before any command in the tree (including nested sub-apps), so no
command repeats the load:

```python
from .config import config_handle, config   # handle for bootstrap; config (proxy) for use

@app.callback()
def _bootstrap(database_host: Annotated[str | None, typer.Option()] = None):   # global config flags
    config_handle.bind(TyperSource())        # resolve the proxy's base once, post-parse

@app.command()
def serve():
    run(config)                              # ambient value, already bound
```

Config-overriding flags live on the callback (group-level), not on individual subcommands: the
callback parses before a subcommand's own options exist, and a flag that tweaks _configuration_
is naturally global. Per-command flags that are not config stay on their command. (If a config
flag must live on a single subcommand, a `@with_config`-style decorator on that command performs
the bind at command-invocation time instead.)

---

## 11. Testing

### 11.1 Why the value path is trivial to test

A first-class goal, not a consequence. Because configuration is a plain value with no global
identity, a test constructs the value it wants instead of mutating and restoring shared state.

### 11.2 Core testing primitives (and deferring `pytest-confiq`)

The core provides the testing primitives directly, with no pytest dependency (ADR 0028, 0059):

- **`MemorySource(mapping)`** — immutable in-process source for static test data and overrides.
- **`MutableMemorySource(mapping=None)`** — thread-safe mutable in-process source with `replace()`,
  deep-merging `merge()`, and `clear()`, enabling zero-mocking tests of `ConfigHandle.reload()` and
  reload subscribers (ADR 0059, 0068).
- **`spec.with_sources(*extra_sources)`** and **`spec.with_overrides(overrides)`** — pure helpers for
  appending runtime sources or highest-precedence overrides (supporting nested dicts and top-level
  dotted shorthand, ADR 0064) to a `ResolutionSpec`.
- **`config_handle.override(data)`** — per-handle `ContextVar`-based scoped data overlay supporting
  both `with` and `async with`, stacked nesting, and top-level dotted shorthand; read only by that
  `LazyConfig` handle (`load()` and sibling handles never consult it; retired the earlier
  module-level `confiq.context`, ADR 0028, 0063, 0064).

An earlier plan for a separate `pytest-confiq` companion plugin (ADR 0016) was **deferred** in
ADR 0059: autouse `os.environ`/`cwd` mutation fights confiq's explicitness ethos, an untyped
`config: Any` fixture loses static type safety, and putting `bound_to()` / `MutableMemorySource`
directly in core removes the primary reasons a plugin existed. Users writing end-to-end CLI or
file/env tests isolate inputs explicitly with pytest's built-in `tmp_path` and `monkeypatch`.

### 11.3 Testing code that uses `LazyConfig`

`LazyConfig` (§8.4) reintroduces a module-level ambient object, so code that reads `config` needs
explicit lifecycle binding in tests. Two core mechanisms keep those tests free of mocking
(ADR 0031, 0059):

- **Scoped test binding via `bound_to()`.** `with config_handle.bound_to(test_settings):` binds
  the handle directly to an already-constructed `Settings(...)` value (or a test `ResolutionSpec`)
  without touching production sources, and restores the prior bound state on exit. A user can bind
  per test or write a 5-line fixture in `conftest.py` that binds a default test `Settings` for the
  suite.
- **Override-aware reads via `config_handle.override()`.** Once a test base is bound, individual
  tests (sync via `with` or async via `async with`) can override specific fields cleanly:
  `with config_handle.override({"database.host": "test-db", "dry_run": True}):` deep-merges over
  the bound base (and any enclosing override block), validates through the schema adapter, and
  reverts automatically when the block exits (ADR 0063, 0064).
- **Unbound by default.** Because `bind()` does not run automatically in tests, an accidental read
  of ambient `config` without binding raises a clear `UnboundConfigError` rather than leaking a
  production default. Non-proxy users are unaffected — their testing is §11.1 with plain values.

---

## 12. Extension and packaging

### 12.1–12.3 Extension surfaces

- **Built-in cloud sources behind extras** (`confiq[aws]`, …) ship in-tree so they share one
  `Source` contract and release in lockstep with it.
- **A `confiq.sources` entry-point group** lets third parties publish sources discovered
  without a pull request. Consumption semantics: the group is a _discoverability naming
  convention_ — tooling and humans can enumerate installed source packages — and the core
  does nothing with it at runtime. Sources are classes the user imports and instantiates
  into the source list; there is no registry, no auto-loading, and confiq does not
  register its own built-ins in the group.
- **pluggy hookimpls and focused public namespaces** (`confiq.plugins`, ADR 0064) cover stateless
  transforms and adapter resolution, including `confiq_get_schema_adapter`. Everyday user types
  (including `Source`, `SyncSource`, and `AsyncSource`) live in `confiq`, advanced CLI/alias source
  protocols live in `confiq.source`, and extension types (`ConfiqSpec`, `SchemaAdapter`, `hookimpl`,
  `FieldAnnotations`, `FetchedEntry`, `Provenance`, `Plugins`) live in `confiq.plugins`.
- **Plugins are part of the resolution spec** (§7.1), not a handle responsibility: the same
  `plugins` apply whether you `load()` once or hold a `ConfigHandle`, and they persist across a
  handle's reloads because the handle persists its spec. (If per-handle plugin _isolation_ ever
  proves necessary, it returns as a spec built per handle — never as a handle-owned manager.)

### 12.4 Dependency discipline

The governing rule (Koanf-style): **the core depends on nothing optional.** Core runtime
dependencies are `pydantic` (≥2), `pluggy`, and `typing-extensions` (for `Self`/`Protocol`
back-compat on the 3.10 floor). Everything else sits behind an extra:
CLI frameworks (`[click]`, `[typer]`; `[cli]` for both), dotenv (`[dotenv]`), non-stdlib loaders (`[yaml]`, `[toml]`), remote
filesystems (`[remote]`, fsspec), cloud SDKs (`[aws]`/`[gcp]`/`[vault]`), and the
**live-reload layer** — `ConfigHandle`, its notification machinery, and `blinker` — behind
`[reload]`. A user who only reads environment variables installs nothing but the core, and the
load-once majority never pays for reload. Local file reading uses the stdlib, so `fsspec` is
needed only for remote URIs.

---

## 13. Error handling

```
ConfiqError                     # base
├── SourceError                 # a source failed to fetch (malformed input, I/O)
│   └── SourceNotFoundError     # a required source's backing input is absent (§5.5, ADR 0040)
├── SchemaError                 # no adapter for the schema type, or schema misconfigured
│   ├── AmbiguousBindingError         # a CLI param name matches >1 config leaf (§10.2, ADR 0027)
│   ├── UnknownBindTargetError        # a ConfigBind / alias target is not a schema field (ADR 0027, 0048)
│   └── IntermediateBindTargetError   # a ConfigBind / alias target is a node, not a leaf (ADR 0049)
├── MissingConfigError          # a required field is absent from all sources
├── ConfigValidationError       # validation/coercion failed
├── AsyncRequiredError          # sync entry point met an async source or async subscriber (ADR 0066)
└── UnboundConfigError          # dereferenced an unbound LazyConfig proxy (also subclasses AttributeError; ADR 0065)
```

A missing _optional dependency_ is intentionally not in this tree: it surfaces as a stdlib
`ImportError` naming the extra (§5.7), because it is an install-time programmer error, not a
runtime config failure.

Both `MissingConfigError` and `ConfigValidationError` hold `contexts: tuple[ErrorContext, ...]` —
one `ErrorContext(field_path, sources, message)` frozen dataclass per failure, because the
validation engine (§4.5) reports every failure in one raise and confiq preserves that
yield rather than reporting only the first. `field_path` values are dotted paths in the
§4.3 path-table key space (empty string for root `@model_validator` errors, rendered as `<root>`),
`sources` names the winning source (falling back to descendant leaves for section-level
`extra_forbidden` errors), and `message` carries the secret-safe validation reason (redacted on
secret paths so custom validators cannot echo secret input). Classification: if every underlying
error is a missing-field error, raise `MissingConfigError`; otherwise raise one
`ConfigValidationError` carrying every context, missing and invalid alike. The human-readable
message renders all contexts; `err.field_path` and `err.sources` remain as forwarding properties
to `contexts[0]` for the dominant single-error case, so existing call sites require no
changes. `ErrorContext` is a standalone passable value: an error formatter or logger can
accept it directly without the full exception object, and it is the single evolution
point for future diagnostic extensions (provenance detail, structured output). (ADR 0025,
amended by ADR 0029.) Fields annotated with Pydantic `Secret*` types (`SecretStr`,
`SecretBytes`, `Secret[T]`) are protected from leaking raw values in validation/parser
error output wherever field metadata exists (ADR 0055).

Two obligations apply to every error the library raises:

- **A guarantee the user relies on is honored or refused, never silently dropped.**
  Where a contract cannot be upheld (such as `ConfigHandle`'s recursive frozen-schema
  requirement, ADR 0057, or an async-only source passed to sync `load()`), confiq
  refuses at the earliest moment rather than silently weakening the guarantee.
- **Every refusal names a remediation path.** A "no" without a "do this instead" is a
  bug against the UX principle (§2). The exemplar is `load()` rejecting an async
  source while pointing the caller to `load_async()` (§7.2); the same standard applies
  to the recursive frozen-schema requirement (§8.2), the unbound proxy read (§8.4), and
  the CLI-binding ambiguity error (§10.2).

---

## 14. Provisional decisions and open questions

### 14.1 Provisional signature decisions

These signature-level points were not separately deliberated; the conservative call is
recorded here and is easy to override. (The earlier `plugins`-on-handle and `loop`-parameter
questions are now resolved — plugins live in the `ResolutionSpec` (§7.1) and the `loop`
parameter is gone (§9.3) — so they are no longer open.)

1. **`ConfigHandle.current` is a property** (not a method). **RESOLVED: kept as a property** —
   reads more naturally for an immutable snapshot and avoids `handle.current()`.
2. **`load()`'s convenience form takes `schema` and `sources` positionally** (positional-or-
   keyword), with `profile` and `plugins` keyword-only. **RESOLVED (ADR 0046):** kept
   positional-or-keyword — the signature §7.2 already writes and every example uses; the
   keyword-only-`sources` alternative was declined as needlessly restrictive. `load_async`
   mirrors it. (The skeleton's positional-only `/` was a bug that forbade the
   `load(Settings, sources=[...])` form the examples rely on. ADR 0061 later moved prebuilt-spec
   execution onto `ResolutionSpec` methods, leaving `load()` / `load_async()` with only this
   signature.)
3. **`on_reload(subscriber, *, weak=False)` passes `(old, new)` and returns a disconnect callable.
   — RESOLVED: kept, amended by ADR 0063.** `old` earns its place — a diffing subscriber ("act
   only on what changed") needs it, and passing it is free since the handle holds it during the
   swap. ADR 0063 changed the default to `weak=False` (strong reference) so lambdas and local
   closures are not silently collected, while keeping `weak=True` as an explicit opt-in. (ADR 0051
   records the surrounding reload reconciliations.)

### 14.2 Open scope questions

These resolved through discussion as implementation reached them (a culling pass was
declined — ADR 0034). All four items are now **resolved** and kept here as a record.

1. **`MergeMode.FILL`: keep or remove. — RESOLVED: removed (ADR 0036).** FILL was
   position-redundant (a FILL source anywhere equals the same source at the bottom of the
   list with `OVERRIDE`); its only non-redundant value was enforced intent — a fallback
   that cannot be ruined by reordering. That guard rail did not justify a permanent second
   merge mode plus its provenance bookkeeping, and the reorder footgun it guarded is already
   diagnosable via provenance (§6.4). The entire `mode` concept was removed with it (§5.1,
   §6.3); re-adding later is additive and non-breaking.
2. **Schemaless mode: keep or remove. — RESOLVED: kept (ADR 0038).** An empty `BaseModel`
   with `extra="allow"` is a different product (it still requires a pydantic model), and
   ADR 0037 already leans on schemaless as a reliable untyped debugging view; the untyped
   merged-config capability is inherent to the config problem. ADR 0062 later retired the
   `schema=None` sentinel in favor of passing `SchemalessConfig` directly, eliminating the
   internal `T | SchemalessConfig` union and all `@overload`s.
3. **Async source support: a problem-boundary question.** (Reframed by ADR 0035 — the
   prior cost framing is retired; maintenance burden is not an admissible factor.)
   Decided per capability:
   - **Async fetch** (`AsyncSource`, `load_async`, `resolve_async`). **RESOLVED: ships
     (ADR 0047).** Async-native fetch is a mainstream shape a config source takes and is
     within the problem's reasonable range; the no-async workaround corrupts provenance
     (await-then-`MemorySource` records the origin as "memory"), a defect against §1; and
     the color-agnostic pipeline (§9.4) was built for exactly this, so the entry points are
     drift-proof shells over `_resolve_from_fetched`. Fetch uses **unbounded
     `asyncio.gather`** (order-preserving; concurrency bounding is the source's/client's
     responsibility, not a spec knob) with sync sources run inline and **no `to_thread`
     bridge** in either direction (it would drop ContextVars, the ADR 0013 hazard). Async
     _built-in_ sources are still not shipped — a built-in wrapping a sync-first SDK would be
     false structure; the extension point receives a genuinely-async source (e.g. a remote
     `FileSource` over fsspec `AsyncFileSystem`) honestly when one is built.
   - **Async reload** (`reload_async`). **RESOLVED: ships (ADR 0050).** It is _essential_
     complexity of the live-reload sub-problem in async services — a blocking re-fetch parks the
     event loop under traffic — and `load_async` (the fetch half) already exists, so it is a thin
     shell over the same swap/notify skeleton as sync `reload()`, differing only at the recompute
     (`await load_async`) and an async-subscriber gather. With this and the fetch half, §14.2 #3
     is fully resolved.
4. **Resolution observability as first-class surface. — RESOLVED: ships (ADR 0043, 0056).**
   ADR 0043 resolved the structural half (retaining `ResolvedSnapshot` at the color-agnostic
   seam). ADR 0056 specifies the public surface: `explain()` and `explain_async()` mirroring
   `load()` / `load_async()`, returning a frozen `Explanation[T]` with `value: T` and per-leaf
   `FieldOrigin` entries carrying the winning source (or `<default>`), shadowed override trail,
   and automatic masking for Pydantic `Secret*` fields (ADR 0055).

---

## 15. Non-goals

Deliberate refusals, recorded so they do not creep back in:

- **No value interpolation or expression DSL.** Computed values are a source's job, not the
  value's.
- **No magic environment discovery.** Precedence and profile selection are always explicit.
- **No library-owned global singleton.** Ambient access is built by the application.
- **`confiq` does not own or generate CLI commands.** It is strictly a consumer of whichever CLI
  framework the application uses (ADR 0058).
- **No mandatory optional dependencies.** The core installs no CLI framework, dotenv parser,
  remote-filesystem layer, or cloud SDK.
- **No sync→async bridging.** Sync entry points reject async sources rather than smuggling an
  event loop into a worker thread.
- **No background machinery for reload.** Reload runs subscribers inline on the thread that
  called `reload()` / the loop that awaited `reload_async()`; there is no daemon thread and no
  stored event loop. Live reload is also not in the core — it lives behind the `[reload]` extra.
- **No breadth for its own sake.** Every public concept taxes every user who must read
  about it to rule it out. A capability serving users outside the §1 triangle must earn
  its concept cost explicitly — an orientation, not a rule (§2, ADR 0034).
