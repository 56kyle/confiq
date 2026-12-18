"""Module defining a base for configuration field schema adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol
from typing import TypeVar
from typing import runtime_checkable


if TYPE_CHECKING:
    from collections.abc import Mapping

    from confiq._types import FieldAnnotations


_T_co = TypeVar("_T_co", covariant=True)


@runtime_checkable
class SchemaAdapter(Protocol[_T_co]):
    """Defines an adapter between the resolver and a supported schema kind."""

    def field_metadata(self) -> FieldAnnotations:
        """Return the schema's path table: dotted path -> Annotated extras (ADR 0026).

        One entry per fixed path reachable from the schema root, recursing through
        nested models, dataclasses, and TypedDicts. Elements of list-of-model fields
        and union branches contribute no per-element paths.
        """
        ...

    def validate(self, data: Mapping[str, Any]) -> _T_co:
        """Validate the given data and coerce it into an instance of its declared type.

        Raises pydantic.ValidationError when the data does not satisfy the schema.
        """
        ...
