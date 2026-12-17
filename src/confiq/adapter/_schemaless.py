"""Module defining the schemaless adapter for confiq."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from confiq._schemaless import SchemalessConfig


if TYPE_CHECKING:
    from collections.abc import Mapping

    from confiq._types import FieldAnnotations


class SchemalessAdapter:
    """SchemaAdapter selected when schema=None (design.md §7.4).

    Deliberately asymmetric with the schema'd adapters — it holds no schema and takes no
    constructor argument — yet satisfies SchemaAdapter[SchemalessConfig] structurally.
    """

    def field_metadata(self) -> FieldAnnotations:
        """Returns an empty path table; schemaless mode has no fixed fields (§7.4)."""
        return {}

    def validate(self, data: Mapping[str, Any]) -> SchemalessConfig:
        """Wraps the merged mapping in a read-only SchemalessConfig (§7.4)."""
        return SchemalessConfig(data)
