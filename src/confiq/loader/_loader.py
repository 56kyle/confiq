"""Protocol and top-level mapping validator for byte-to-mapping loaders."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from typing_extensions import Protocol
from typing_extensions import runtime_checkable

from confiq._paths import is_object_mapping
from confiq._paths import validate_str_keyed_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping


@runtime_checkable
class Loader(Protocol):
    """Protocol for parsing raw configuration bytes into a mapping."""

    suffixes: frozenset[str]

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse *raw* bytes into a configuration mapping."""
        ...


_NON_MAPPING_MESSAGE: str = "top-level must be a mapping"


def ensure_mapping(value: object) -> dict[str, Any]:
    """Validate *value* is a str-keyed mapping, raising ValueError otherwise (ADR 0041)."""
    if not is_object_mapping(value):
        raise ValueError(f"{_NON_MAPPING_MESSAGE}, got {type(value).__name__}")
    return validate_str_keyed_mapping(value)
