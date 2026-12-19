"""Shared dotted-path lookup, nested-mapping write, and mapping-validation helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any


if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence

    from typing_extensions import TypeGuard


_EMPTY_SEGMENTS_MESSAGE: str = "path segments must not be empty"


@dataclass(frozen=True)
class LookupHit:
    """Wrapper distinguishing a present path holding None from an absent path."""

    value: object


def is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    """Report whether *value* is a Mapping without assuming its key type."""
    return isinstance(value, Mapping)


def is_object_dict(value: object) -> TypeGuard[dict[object, object]]:
    """Report whether *value* is a dict without assuming its key type."""
    return isinstance(value, dict)


def is_str_dict(value: object) -> TypeGuard[dict[str, object]]:
    """Report whether *value* is a dict whose immediate keys are all str."""
    if not is_object_dict(value):
        return False
    return all(isinstance(key, str) for key in value)


def validate_str_keyed_mapping(value: object) -> dict[str, Any]:
    """Validate *value* is a Mapping whose keys (and nested mapping keys) are all str.

    Returns a new dict copy with nested mappings converted to plain dicts recursively.
    Raises ValueError when *value* is not a mapping or contains a non-string key.
    """
    if not is_object_mapping(value):
        raise ValueError(f"expected a mapping, got {type(value).__name__}")
    return _copy_str_mapping(value, path="")


def _copy_str_mapping(mapping: Mapping[object, object], *, path: str) -> dict[str, Any]:
    """Recursively copy *mapping* into a plain dict, refusing any non-string key."""
    validated: dict[str, Any] = {}
    for key, item in mapping.items():
        if not isinstance(key, str):
            location: str = f" at {path!r}" if path else ""
            raise ValueError(f"mapping keys must be str{location}, got {type(key).__name__} ({key!r})")
        if is_object_mapping(item):
            child_path: str = f"{path}.{key}" if path else key
            validated[key] = _copy_str_mapping(item, path=child_path)
        else:
            validated[key] = item
    return validated


def read_mapping_path(data: Mapping[str, Any], segments: Sequence[str]) -> LookupHit | None:
    """Return LookupHit for a dotted path in *data*, or None if any segment is missing."""
    if not segments:
        return None
    current: object = data
    for segment in segments:
        if not is_object_mapping(current):
            return None
        if segment not in current:
            return None
        current = current[segment]
    return LookupHit(value=current)


def insert_mapping_path(root: dict[str, Any], segments: Sequence[str], value: object) -> None:
    """Write *value* at *segments* inside *root*, creating or replacing non-dict intermediates.

    Raises ValueError when *segments* is empty.
    """
    if not segments:
        raise ValueError(_EMPTY_SEGMENTS_MESSAGE)
    cursor: dict[str, object] = root
    for segment in segments[:-1]:
        existing: object = cursor.get(segment)
        if is_str_dict(existing):
            branch: dict[str, object] = existing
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
