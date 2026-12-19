"""Protocol and top-level mapping validator for byte-to-mapping loaders."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from typing import cast

from typing_extensions import Protocol
from typing_extensions import runtime_checkable


@runtime_checkable
class Loader(Protocol):
    """Protocol for parsing raw configuration bytes into a mapping."""

    suffixes: frozenset[str]

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse *raw* bytes into a configuration mapping."""
        ...


_NON_MAPPING_MESSAGE: str = "top-level must be a mapping"


def ensure_mapping(value: object) -> dict[str, Any]:
    """Return *value* as a dict, or raise ValueError if top-level input is not a mapping (ADR 0041)."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{_NON_MAPPING_MESSAGE}, got {type(value).__name__}")
    return dict(cast("Mapping[str, Any]", value))
