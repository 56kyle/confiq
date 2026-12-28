"""CLI binding resolution and alias-target validation against the schema path table (ADR 0027, 0048, 0049)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from confiq._merge import FetchedEntry
from confiq._paths import insert_mapping_path
from confiq._paths import is_object_mapping
from confiq.adapter._path_table import leaf_paths
from confiq.exceptions import AmbiguousBindingError
from confiq.exceptions import IntermediateBindTargetError
from confiq.exceptions import UnknownBindTargetError
from confiq.source._source import AliasedSource
from confiq.source._source import BindingSource


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq._cli import ConfigBind
    from confiq._types import FieldAnnotations
    from confiq.source._source import RawBinding
    from confiq.source._source import Source


@dataclass(frozen=True)
class ContributedEntry:
    """Source paired with its fetched mapping at the fetch-to-bind boundary (ADR 0049).

    ``data`` is the fetched config-path mapping for normal sources and None for a
    BindingSource, whose config-path contribution is computed during binding.
    """

    source: Source
    data: Mapping[str, Any] | None


def validate_source_aliases(contributed: Sequence[ContributedEntry], metadata: FieldAnnotations) -> None:
    """Refuse any aliased source whose declared target is not a leaf in *metadata* (ADR 0048)."""
    leaves: frozenset[str] = leaf_paths(metadata)
    for entry in contributed:
        if isinstance(entry.source, AliasedSource):
            _validate_alias_targets(entry.source, leaves, metadata)


def bind_sources(
    contributed: Sequence[ContributedEntry],
    metadata: FieldAnnotations,
) -> list[FetchedEntry]:
    """Rewrite binding-source contributions into config-path entries before merge (ADR 0049)."""
    leaves: frozenset[str] = leaf_paths(metadata)
    entries: list[FetchedEntry] = []
    for entry in contributed:
        source: Source = entry.source
        if isinstance(source, BindingSource):
            entries.append(_bind_binding_source(source, leaves, metadata))
        else:
            payload: Mapping[str, Any] = entry.data if entry.data is not None else {}
            entries.append(FetchedEntry(source.name, payload))
    return entries


def resolve_binding(
    binding: RawBinding,
    leaves: frozenset[str],
    metadata: FieldAnnotations,
) -> str | None:
    """Resolve a raw CLI *binding* to a leaf config path, or None if it does not participate (ADR 0027).

    Explicit ConfigBind(path) binds after leaf validation; ConfigBind(None) opts out. Without
    a marker, convention matching binds when exactly one leaf matches, raises
    AmbiguousBindingError when multiple match, and returns None when none match.
    """
    marker: ConfigBind | None = binding.bind
    if marker is not None:
        if marker.path is None:
            return None
        return _require_leaf_path(marker.path, leaves, metadata)
    matches: list[str] = sorted(leaf for leaf in leaves if leaf.replace(".", "_") == binding.name)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise AmbiguousBindingError(binding.name, tuple(matches))
    return None


def _validate_alias_targets(
    source: AliasedSource,
    leaves: frozenset[str],
    metadata: FieldAnnotations,
) -> None:
    """Refuse any declared alias target on *source* that is not a schema leaf (ADR 0048, 0064)."""
    raw_aliases: object = getattr(source, "aliases", None)
    alias_map: Mapping[object, object] = raw_aliases if is_object_mapping(raw_aliases) else {}
    for target in source.alias_targets:
        if target in leaves:
            continue
        if target in metadata:
            raise IntermediateBindTargetError(target)
        hint: str | None = _alias_swap_hint(target, alias_map.get(target), leaves, metadata)
        raise UnknownBindTargetError(target, hint=hint)


def _alias_swap_hint(
    target: str,
    mapped_value: object,
    leaves: frozenset[str],
    metadata: FieldAnnotations,
) -> str | None:
    """Build a remediation hint when *target* and *mapped_value* appear swapped in an alias map."""
    if not isinstance(mapped_value, str):
        return None
    if mapped_value in leaves:
        return (
            "Did you swap key and value? aliases maps dotted config paths to external names, "
            + f"e.g. {{{mapped_value!r}: {target!r}}}."
        )
    if mapped_value in metadata:
        return (
            f"Did you swap key and value? {mapped_value!r} names a config section, not a leaf; "
            + "aliases maps dotted leaf paths to external names."
        )
    return None


def _bind_binding_source(
    source: BindingSource,
    leaves: frozenset[str],
    metadata: FieldAnnotations,
) -> FetchedEntry:
    """Map each participating raw binding on *source* into a nested config-path FetchedEntry."""
    nested: dict[str, Any] = {}
    for binding in source.raw_bindings():
        path: str | None = resolve_binding(binding, leaves, metadata)
        if path is None:
            continue
        insert_mapping_path(nested, path.split("."), binding.value)
    return FetchedEntry(source.name, nested)


def _require_leaf_path(path: str, leaves: frozenset[str], metadata: FieldAnnotations) -> str:
    """Return *path* if it names a schema leaf, else raise IntermediateBindTargetError or UnknownBindTargetError."""
    if path in leaves:
        return path
    if path in metadata:
        raise IntermediateBindTargetError(path)
    raise UnknownBindTargetError(path)
