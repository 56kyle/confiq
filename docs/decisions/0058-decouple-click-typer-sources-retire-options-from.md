---
status: accepted
date: 2026-12-17
amends: "0027, 0032, 0054"
---

# Decouple `ClickSource` and `TyperSource` as Sibling Classes; Retire `options_from()`

## Context and Problem Statement

Typer 0.26's vendoring of Click (`typer._click`) and explicit withdrawal of Click interop (ADR 0054)
exposed two structural mismatches in confiq's CLI layer:

1. **False inheritance between `TyperSource` and `ClickSource`.** `TyperSource` currently subclasses
   `ClickSource` (`class TyperSource(ClickSource)`). That inheritance forced `ClickSource` to own
   multi-provider context-stack acquisition (`_CONTEXT_STACK_MODULES`, `_ContextOutcome`,
   `_is_missing_module_itself`) solely to accommodate Typer's pre-/post-0.26 split, while making
   `issubclass(TyperSource, ClickSource)` claim an "is-a" relationship that Typer upstream has
   explicitly severed.
2. **Unsustainable CLI option generation (`options_from()`).** `options_from(schema)` (design_d
   §10.4, ADR 0032) emitted bare `click.Option` subclasses (`ConfiqOption` with `confiq_path`) —
   without type inference, boolean flag handling, help strings, short flags, or secret-field
   exclusion — and cannot work at all with Typer ≥ 0.26 (which is function-signature-driven and no
   longer accepts `click.Option` objects). Building a serious option generator across Click, Typer,
   and argparse would pull confiq into maintaining a mini CLI-generation framework (type mapping,
   booleans, lists, short flags, help metadata, excluding `Secret*` fields from CLI args so secrets
   do not leak into `ps` / shell history) — directly fighting §10.1's consumer-first identity.

## Decision Drivers

- **Honest class hierarchy.** `ClickSource` and `TyperSource` integrate with two independent CLI
  frameworks; neither should subclass the other. `ClickSource` should remain minimal and know only
  Click, while `TyperSource` encapsulates Typer's version-branched context acquisition.
- **No-drift sharing where structure genuinely matches (ADR 0035).** While Click's `Context` and
  Typer's vendored `Context` remain structurally identical for snapshot capture (`.params`,
  `.get_parameter_source()`, `.command.params`, `.command.callback`), both sibling sources can
  delegate snapshot extraction to a small shared private helper (`_command_context.py`) without
  inheritance coupling. If Typer's context surface diverges in a future release, `TyperSource` can
  adapt cleanly without affecting `ClickSource`.
- **Bounded, loud Typer acquisition.** Keeping ambient `TyperSource()` (reading `typer._click.globals`
  on ≥ 0.26 and falling back to `click.globals` only when `typer._click` is absent on < 0.26) plus
  explicit `TyperSource(context=ctx)` preserves zero-arg ergonomics while documenting `context=ctx`
  as a first-class, public-API path insulated from private-module churn.
- **Consumer-only CLI identity (ADR 0034, 0035).** confiq exists to _consume_ the CLI framework an
  application already uses, not to generate commands. A half-finished Click-only generator is
  accidental complexity outside the core reconciliation problem.

## Considered Options

### `ClickSource` / `TyperSource` relationship

- **Option A (chosen): Separate sibling classes (`BaseSource` subclasses) sharing a private
  `_command_context.py` module.** `_command_context.py` owns the public `CommandContext` protocol
  and `capture_bindings(ctx: CommandContext) -> tuple[RawBinding, ...]`. `ClickSource` imports
  `click` directly and acquires `click.get_current_context()`; `TyperSource` owns its
  version-branched acquisition (`typer._click.globals`, falling back to `click.globals` when absent).
  Both accept keyword-only `context: CommandContext | None = None`.
- **Option B: Keep `TyperSource(ClickSource)` subclassing.** Rejected: leaves Click carrying Typer's
  multi-provider fallback logic and asserts a false `issubclass` relationship.
- **Option C: Fully duplicated capture implementations with no shared helper.** Rejected: duplicates
  ~60 lines of identical snapshot/annotation extraction while the two context shapes still match
  (ADR 0035).

### Typer context acquisition

- **Option A (chosen): Keep ambient `TyperSource()` across `typer>=0.15.4` (presence-based
  `typer._click.globals` → `click.globals` fallback per ADR 0054) AND document explicit
  `TyperSource(context=ctx)` alongside it.**
- **Option B: Bump floor to `typer>=0.26`.** Rejected: still couples ambient mode to private
  `typer._click.globals` while dropping working support for Typer 0.15–0.25.
- **Option C: Require explicit `TyperSource(ctx)` only.** Rejected: breaks zero-arg symmetry with
  `ClickSource()` when ambient failure is already loud (`RuntimeError`) and `context=ctx` is
  available for callers who prefer zero private-module dependency.

### `options_from(schema)`

- **Option A (chosen): Retire `options_from()` and `ConfiqOption` / `confiq_path`.** Commit cleanly
  to consumer-only CLI integration across Click, Typer, and argparse.
- **Option B: Keep `options_from()` Click-only and build out types, booleans, help text, and
  secret-field exclusion.** Rejected: turns confiq into a partial CLI generator for one framework
  out of three, outside the library's reconciliation identity.

## Decision Outcome

1. **Decouple `ClickSource` and `TyperSource` into sibling classes:**
   - Extract `CommandContext` (public protocol), its supporting private protocols, and
     `capture_bindings(ctx)` into `src/confiq/source/_command_context.py`.
   - `ClickSource(BaseSource)` in `src/confiq/source/_click.py` imports `click` (extra `click`),
     acquires `click.get_current_context()` when `context is None`, and delegates snapshotting to
     `capture_bindings(ctx)`. No multi-provider fallback lives in `_click.py`.
   - `TyperSource(BaseSource)` in `src/confiq/source/_typer.py` imports `typer` (extra `typer`),
     owns the presence-based `("typer._click.globals", "click.globals")` acquisition (ADR 0054's
     narrowed absence-only fallthrough), and delegates snapshotting to `capture_bindings(ctx)`.
   - `issubclass(TyperSource, ClickSource)` is `False`. Both sources document `context=ctx`
     alongside zero-arg ambient construction.
2. **Retire `options_from()` and `ConfiqOption`:**
   - Remove `options_from` from `confiq._cli` and `confiq.__all__`, leaving `_cli.py` focused on
     `ConfigBind`.
   - Remove the `confiq_path` attribute lookup from snapshot capture; marker resolution simplifies
     to callback `ConfigBind` annotation → name↔path convention.
   - CLI integration is now uniformly consumer-only across Click, Typer, and argparse.

### Consequences

**Positive:**

- `ClickSource` becomes tiny, readable, and completely insulated from Typer's upstream changes.
- `TyperSource` can evolve independently if Typer's vendored Click diverges structurally in future
  releases, while avoiding duplicate capture logic today.
- Removing `options_from()` eliminates a Click-only partial generator, removes `ConfiqOption` /
  `confiq_path` special-casing from capture, and prevents accidentally generating CLI flags for
  `Secret*` fields.
- All three CLI frameworks (Click, Typer, argparse) now follow the exact same consumer-only model.

**Negative:**

- Removing `options_from()` is a breaking API change against the pre-release alpha surface for any
  caller wanting schema-generated Click flags.
- `TyperSource()` in ambient mode continues to depend on private `typer._click.globals` (contained
  solely to `_typer.py`, loud `RuntimeError` on breakage, with `TyperSource(context=ctx)` as the
  zero-private-coupling alternative).

## Relationship to Prior ADRs

**Amends ADR 0027, ADR 0032, and ADR 0054.** Retires the `options_from()` / `ConfiqOption` /
`confiq_path` generator portions of ADR 0027 and ADR 0032 (the consumer convention, `ConfigBind`,
and eager-snapshot contract stand unchanged). Replaces ADR 0054's `TyperSource(ClickSource)`
subclassing with sibling classes over `_command_context.py`, preserving ADR 0054's presence-based
acquisition, `CommandContext`, `context=`, and `[click]` / `[typer]` extra split.
