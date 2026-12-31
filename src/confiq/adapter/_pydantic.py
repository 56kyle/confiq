"""Pydantic BaseModel and Pydantic dataclass schema adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from pydantic import TypeAdapter
from typing_extensions import override

from confiq._types import FieldAnnotations
from confiq._types import T
from confiq.adapter._path_table import build_path_table
from confiq.adapter._schema_adapter import SchemaAdapter


if TYPE_CHECKING:
    from collections.abc import Mapping


class PydanticAdapter(SchemaAdapter[T]):
    """SchemaAdapter for Pydantic BaseModel and Pydantic dataclass schemas (design.md §4.4)."""

    def __init__(self, schema: type[T]) -> None:
        self._schema: type[T] = schema
        self._type_adapter: TypeAdapter[T] = TypeAdapter(schema)

    @override
    def field_annotations(self) -> FieldAnnotations:
        """Return the schema path table read from Pydantic field metadata (ADR 0026)."""
        return build_path_table(self._schema)

    @override
    def validate(self, data: Mapping[str, Any]) -> T:
        """Validate and coerce *data* into the declared Pydantic schema via TypeAdapter."""
        return self._type_adapter.validate_python(data)
