---
status: accepted
date: 2026-12-28
amends: "0040, 0048, 0060"
---

# Improve Environment Usability, Top-Level Dotted Overrides, Actionable Diagnostics, and Namespace Focus

## Context and Problem Statement

A three-agent zero-context usability study (two intuition probes and one cold first-time user
walkthrough) identified recurring friction points for new users of `confiq`:

1. **Source precedence needed clearer documentation, not reversal.** While some developers guess
   first-wins from fallback chains, last-wins (`lowest -> highest`) matches Python dict merging
   (`{**a, **b}`), CSS/CLI/env layering, and `with_sources()` / `with_overrides()` append
   semantics. However, docstrings and quickstart examples did not always state lowest-to-highest
   order upfront.
2. **Environment prefix boundary and `.env` parity.**
   - `EnvSource("APP")` appends `delimiter="__"` automatically to match `APP__DATABASE__HOST`.
     New users coming from `pydantic-settings` frequently wrote `EnvSource("APP_")`, silently
     looking for `APP___DATABASE__HOST` and matching zero variables.
   - `DotenvSource` accepted no `prefix` or `delimiter` arguments, forcing users with shared
     prefixed `.env` files to split variables or fall back to `EnvSource`.
3. **Dotted shorthand in override mappings.** Users expected `spec.with_overrides({"db.host": "x"})`
   and `handle.override({"db.host": "x"})` to accept dotted paths just like `aliases` and
   `ConfigBind`, while still preserving literal dots inside nested mapping values (such as
   Kubernetes labels `{"labels": {"app.kubernetes.io/name": "api"}}`).
4. **Alias mapping direction.** `aliases={"database.url": "DATABASE_URL"}` maps dotted config paths
   to external variable names. Users occasionally reversed key and value (`{"DATABASE_URL":
   "database.url"}`) and received a generic `UnknownBindTargetError` without a hint.
5. **Root namespace clutter and diagnostic gaps.**
   - Top-level `confiq.__all__` exported internal/plugin-author types (`FetchedEntry`,
     `FieldAnnotations`, `Provenance`, `hookimpl`, `Plugins`, `CommandContext`) while omitting the
     source protocols (`Source`, `SyncSource`, `AsyncSource`) needed by users writing custom
     sources.
   - Passing a custom source missing `name` or `profile` produced a bare `TypeError` without naming
     the missing attributes.
   - Passing `dict` as a schema produced a generic `SchemaError` without pointing to
     `SchemalessConfig` or `ResolutionSpec.schemaless()`.

## Decision Drivers

- **Prevent silent footguns without changing sound core semantics.** Keep last-wins precedence,
  uniform `delimiter="__"`, and `config_path -> external_name` aliases, while turning likely
  mistakes into explicit warnings or targeted remediation hints.
- **Keep nested mapping values lossless.** Dotted-key convenience must never corrupt literal dotted
  keys inside user `dict[str, Any]` fields.
- **Align the root namespace with everyday tasks.** Everyday users should find `Source`,
  `SyncSource`, and `AsyncSource` in `confiq`, while plugin authors import hook and pipeline types
  from `confiq.plugins`.
- **Make every public docstring self-contained.** Readers inspecting `help(...)` or IDE hover text
  should understand parameters and behavior without chasing ADR numbers.

## Considered Options

### Environment prefix boundary

- **Option A: Change default delimiter to `_` or strip trailing underscores silently.** Breaks
  multi-word field names (`max_connections`) or hides an ambiguous prefix configuration.
- **Option B (chosen): Keep uniform `delimiter="__"`, add optional keyword-only `prefix=""` and
  `delimiter="__"` to `DotenvSource`, and emit a `UserWarning` whenever a non-empty `prefix` ends
  with `delimiter` or `delimiter[0]`.** Preserves unambiguous `APP__MAX_CONNECTIONS` splitting,
  gives `DotenvSource` full parity with `EnvSource`, and warns loudly on `EnvSource("APP_")` or
  `DotenvSource(prefix="APP_")` with a concrete `prefix='APP'` suggestion.

### Dotted keys in overrides

- **Option A (chosen): Expand top-level dotted keys only via a shared `expand_dotted_overrides()`
  helper.** Expands `"db.host": "x"` into `{"db": {"host": "x"}}`, leaves keys inside nested
  mappings untouched so literal dots in fields like `labels` survive, and raises `ValueError` on
  empty segments or intra-dict conflicts (e.g., `{"db": {"host": "a"}, "db.host": "b"}`).
- **Option B: Expand dotted keys recursively at every nesting depth.** Corrupts literal dotted keys
  inside `dict[str, str]` config fields.
- **Option C: Reject dotted keys everywhere and require nested dicts.** Inconsistent with dotted
  paths used in `ConfigBind`, `aliases`, `FieldOrigin.path`, and `ErrorContext.field_path`.

### Public namespace split

- **Option A: Keep all symbols in root `confiq.__all__`.** Crowds IDE autocomplete with plugin
  internals while hiding `Source` / `SyncSource` / `AsyncSource` in `confiq.source`.
- **Option B (chosen): Promote `Source`, `SyncSource`, and `AsyncSource` into `confiq`, move
  plugin/pipeline types into `confiq.plugins`, and export `CommandContext` and `AliasedSource`
  from `confiq.source`.** Keeps root `confiq` focused on application code and separates the plugin
  authoring surface cleanly.

## Decision Outcome

Chosen options: **Option B** (environment prefix boundary), **Option A** (top-level dotted
overrides), **Option B** (focused public namespace), plus targeted error hints and reaffirmed
last-wins precedence.

1. **Precedence:** Reaffirmed lowest-to-highest (last-wins) source order and stated it
   explicitly across `ResolutionSpec`, `load`, `load_async`, `explain`, `explain_async`, README,
   and usage docs.
2. **`EnvSource` and `DotenvSource`:**
   - Added `warn_trailing_prefix_delimiter()` in `source/_env_mapping.py`, called from both
     `EnvSource.__init__` and `DotenvSource.__init__`.
   - Added keyword-only `prefix: str = ""` and `delimiter: str = "__"` to `DotenvSource` with
     empty-delimiter validation matching `EnvSource`.
3. **Top-level dotted overrides:**
   - Added `expand_dotted_overrides()` in `confiq._paths` and wired it into both
     `ResolutionSpec.with_overrides()` and `LazyConfig.override()`.
   - Top-level dotted keys expand; keys inside nested dicts stay literal; malformed segments and
     intra-dict collisions raise `ValueError`.
4. **Alias swap diagnostic:**
   - Added `aliases` property to `EnvSource` and `DotenvSource`, optional `hint: str | None = None`
     to `UnknownBindTargetError`, and swapped key/value detection in `_bind._validate_alias_targets()`
     that suggests the corrected `{path: env_var}` form when the mapped value matches a schema leaf
     (or notes when it matches a non-leaf section).
5. **Focused namespaces and diagnostics:**
   - Added `src/confiq/plugins.py` exporting `ConfiqSpec`, `FetchedEntry`, `FieldAnnotations`,
     `Plugins`, `Provenance`, `SchemaAdapter`, and `hookimpl`.
   - Exported `Source`, `SyncSource`, and `AsyncSource` from `confiq`; exported `AliasedSource` and
     `CommandContext` from `confiq.source`; removed plugin/internal types from `confiq.__all__`.
   - Updated `require_source_sequence()` to list missing `Source` protocol attributes (`name`,
     `profile`) in `TypeError`.
   - Updated `resolve_schema_adapter()` to hint `SchemalessConfig` / `ResolutionSpec.schemaless()`
     when passed `dict`.
   - Updated `_NOT_BOUND_MESSAGE` to name `bind()`, `bind_value()`, and `bound_to()`, and made
     public class and `__init__` docstrings self-contained.

## Consequences

**Positive:**
- Common first-time mistakes (`EnvSource("APP_")`, swapped `aliases`, missing `profile` on a custom
  source, passing `dict` for schemaless) now surface an immediate warning or remediation hint.
- Override mappings accept dotted shorthand without breaking literal dotted keys in nested maps.
- Root `confiq` exports cover normal application and custom-source use cleanly, while `confiq.plugins`
  provides a clear home for extension authors.

**Negative:**
- Breaking pre-1.0 import move for `hookimpl`, `Plugins`, `FetchedEntry`, `FieldAnnotations`,
  `Provenance` (now `confiq.plugins`) and `CommandContext` (now `confiq.source`). Acceptable
  pre-1.0 while the package has no external users.
- If a schema has a top-level field whose literal name contains a dot in schemaless mode,
  `with_overrides()` treats a top-level dotted key as nested path shorthand; nested dict fields
  (such as `labels`) remain unaffected.
