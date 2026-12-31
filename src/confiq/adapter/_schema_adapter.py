"""Protocol defining the adapter boundary between the resolver and a schema kind."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

from typing_extensions import Protocol
from typing_extensions import runtime_checkable


if TYPE_CHECKING:
    from collections.abc import Mapping

    from confiq._types import FieldAnnotations


_T_co = TypeVar("_T_co", covariant=True)


@runtime_checkable
class SchemaAdapter(Protocol[_T_co]):
    """Adapter contract between the resolver and a supported schema kind."""

    def field_annotations(self) -> FieldAnnotations:
        """Return the schema path table mapping dotted paths to Annotated extras (ADR 0026).

        Includes one entry per fixed path reachable from the schema root across nested
        models, dataclasses, and TypedDicts. Stops at scalars, collections, and unions.
        """
        ...

    def validate(self, data: Mapping[str, Any]) -> _T_co:
        """Validate *data* and coerce it into the declared schema type.

        Raises pydantic.ValidationError when *data* does not satisfy the schema.
        """
        ...
