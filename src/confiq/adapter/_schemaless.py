"""Schemaless adapter selected when schema is None."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from typing_extensions import override

from confiq._schemaless import SchemalessConfig
from confiq.adapter._schema_adapter import SchemaAdapter


if TYPE_CHECKING:
    from collections.abc import Mapping

    from confiq._types import FieldAnnotations


class SchemalessAdapter(SchemaAdapter[SchemalessConfig]):
    """SchemaAdapter for untyped resolution when schema=None (design.md §7.4)."""

    @override
    def field_metadata(self) -> FieldAnnotations:
        """Return an empty path table because schemaless mode has no fixed schema fields."""
        return {}

    @override
    def validate(self, data: Mapping[str, Any]) -> SchemalessConfig:
        """Wrap *data* in a read-only SchemalessConfig."""
        return SchemalessConfig(data)
