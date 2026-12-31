---
status: accepted
date: 2026-12-31
amends: "0014, 0023, 0026, 0055, 0059, 0060"
---

# Rename `MutableMemorySource.update` to `merge` and `SchemaAdapter.field_metadata` to `field_annotations`

## Context and Problem Statement

A package-wide function naming audit surfaced two public and plugin-surface method names whose names clashed with reader expectations:

1. **`MutableMemorySource.update(data)`** — In Python, `.update(mapping)` strongly signals `dict.update()`'s **shallow** key replacement (`{"db": {"host": "a", "port": 5432}}.update({"db": {"host": "b"}})` drops `"port"`). `MutableMemorySource.update()` actually performs a full confiq **deep-merge** via `merge_sources()`, silently subverting Python's shallow-update convention.
2. **`SchemaAdapter.field_metadata()`** — Sounds like Pydantic's `FieldInfo` descriptors (types, defaults, constraints), whereas the method returns `FieldAnnotations` (`Mapping[str, tuple[object, ...]]` mapping dotted paths to `Annotated` extras).

## Decision Drivers

- **Names should match reader expectations without requiring body inspection.** Public methods must communicate their actual contract — especially deep-merge vs. shallow overwrite.
- **Align method names with their domain vocabulary and return types.** `merge()` aligns with `confiq`'s merge semantics (`merge_sources`), and `field_annotations()` aligns directly with `FieldAnnotations`.
- **Clean pre-1.0 surface.** With no external users yet, fix public naming mismatches directly rather than carrying aliases.

## Considered Options

### `MutableMemorySource` deep-merge method

- **Option A:** Keep `update(data)`. Rejected: clashes with `dict.update()`'s shallow overwrite semantics.
- **Option B:** Rename to `deep_update(data)`. Accurate, but less idiomatic alongside confiq's `merge_sources` / merge semantics terminology.
- **Option C (chosen):** Rename to `merge(data)`, pairing cleanly with `replace(data)` and `clear()`.

### `SchemaAdapter` path-table method

- **Option A:** Keep `field_metadata()`. Rejected: suggests full field descriptors rather than `FieldAnnotations`.
- **Option B:** Rename to `path_table()`. Matches `build_path_table()`, though less explicit about the mapped values (`Annotated` extras).
- **Option C (chosen):** Rename to `field_annotations()`, matching its `FieldAnnotations` return type directly.

## Decision Outcome

1. Renamed `MutableMemorySource.update(data)` to `MutableMemorySource.merge(data)` (`src/confiq/source/_memory.py`).
2. Renamed `SchemaAdapter.field_metadata()` to `SchemaAdapter.field_annotations()` across the protocol (`src/confiq/adapter/_schema_adapter.py`), all built-in adapters (`_pydantic.py`, `_dataclass.py`, `_typeddict.py`, `_schemaless.py`), resolver/lazy call sites, tests, and living docs.
3. Accompanying internal naming alignment (non-public, recorded for context): `_notify_sync_rejecting_awaitables`, `_notify_sync_collecting_awaitables`, `validate_and_copy_aliases`, `copy_str_keyed_mapping`, `parse_configured_fields`, `_insert_convention_keys`, `_insert_aliased_keys`, `_insert_non_conflicting_entry`, `write_mapping_path`, and `select_sync_sources`.

## Consequences

**Positive:**
- `MutableMemorySource.merge()` signals deep-merge semantics immediately and contrasts sharply with `replace()` and `clear()`.
- `SchemaAdapter.field_annotations() -> FieldAnnotations` aligns the protocol method name with its return type.

**Negative:**
- Breaking pre-1.0 rename for any caller of `MutableMemorySource.update()` or custom `SchemaAdapter` plugin implementing `field_metadata()`. Acceptable pre-1.0.
