"""Shared dotted-path lookup and nested-mapping write helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import cast


if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence


_EMPTY_SEGMENTS_MESSAGE: str = "path segments must not be empty"


@dataclass(frozen=True)
class LookupHit:
    """Wrapper distinguishing a present path holding None from an absent path."""

    value: object


def read_mapping_path(data: Mapping[str, Any], segments: Sequence[str]) -> LookupHit | None:
    """Return LookupHit for a dotted path in *data*, or None if any segment is missing."""
    if not segments:
        return None
    current: object = data
    for segment in segments:
        if not isinstance(current, Mapping):
            return None
        mapping: Mapping[str, object] = cast("Mapping[str, object]", current)
        if segment not in mapping:
            return None
        current = mapping[segment]
    return LookupHit(value=current)


def insert_mapping_path(root: dict[str, Any], segments: Sequence[str], value: object) -> None:
    """Write *value* at *segments* inside *root*, creating or replacing non-dict intermediates.

    Raises ValueError when *segments* is empty.
    """
    if not segments:
        raise ValueError(_EMPTY_SEGMENTS_MESSAGE)
    cursor: dict[str, object] = cast("dict[str, object]", root)
    for segment in segments[:-1]:
        existing: object = cursor.get(segment)
        if isinstance(existing, dict):
            branch: dict[str, object] = cast("dict[str, object]", existing)
        else:
            branch = {}
            cursor[segment] = branch
        cursor = branch
    cursor[segments[-1]] = value


def ancestor_paths(paths: Iterable[str]) -> frozenset[str]:
    """Return every strict dotted ancestor prefix of *paths*."""
    ancestors: set[str] = set()
    for path in paths:
        prefix: str = path
        while "." in prefix:
            prefix = prefix.rpartition(".")[0]
            ancestors.add(prefix)
    return frozenset(ancestors)
