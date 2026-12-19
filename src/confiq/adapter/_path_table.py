"""Shared schema path-table, secret-path, and nested-schema traversal for adapters."""

from __future__ import annotations

import types
import typing
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Annotated
from typing import cast
from typing import get_args
from typing import get_origin
from typing import get_type_hints

from pydantic import Secret
from pydantic import SecretBytes
from pydantic import SecretStr
from pydantic.fields import FieldInfo
from typing_extensions import NotRequired
from typing_extensions import Required

from confiq._paths import ancestor_paths
from confiq._paths import is_object_mapping
from confiq.adapter._kinds import is_base_model
from confiq.adapter._kinds import is_pydantic_dataclass_type
from confiq.adapter._kinds import is_supported_nested_kind
from confiq.exceptions import SchemaError


if TYPE_CHECKING:
    from collections.abc import Iterator
    from collections.abc import Mapping

    from confiq._types import FieldAnnotations


_SECRET_TYPES: tuple[type[object], ...] = (Secret, SecretStr, SecretBytes)
# Optional[T] / typing.Union[A, B] still resolve get_origin() to typing.Union on Python 3.10+.
_TYPING_UNION: object = cast("object", getattr(typing, "Union"))  # noqa: B009  # avoids pyright reportDeprecated on typing.Union


@dataclass(frozen=True)
class NestedSchema:
    """A reachable nested schema struct paired with its dotted path from the root."""

    path: str
    schema: type[object]


@dataclass(frozen=True)
class _SchemaField:
    """A single resolved field descriptor emitted while walking a schema tree."""

    path: str
    field_type: object
    extras: tuple[object, ...]


@dataclass(frozen=True)
class _UnwrappedType:
    """Inner field type paired with collected Annotated metadata extras."""

    field_type: object
    extras: tuple[object, ...]


def is_secret_value(value: object) -> bool:
    """Report whether a runtime *value* is a Pydantic Secret instance (ADR 0055)."""
    return isinstance(value, _SECRET_TYPES)


def secret_paths(schema: type[object] | None) -> frozenset[str]:
    """Return dotted paths whose field annotations use a Pydantic Secret type (ADR 0055).

    Detects SecretStr, SecretBytes, and Secret[T], including inside Optional, Union,
    Annotated, Required, and NotRequired wrappers. Returns an empty set for schemaless
    or non-built-in plugin schemas.
    """
    if schema is None or not is_supported_nested_kind(schema):
        return frozenset()
    return frozenset(field.path for field in _iter_schema_fields(schema) if _is_secret_type(field.field_type))


def iter_nested_schemas(schema: type[object]) -> Iterator[NestedSchema]:
    """Yield every reachable nested schema struct with cycle protection (ADR 0026, 0057).

    Follows the fixed-path recursion boundary of build_path_table: recurses through nested
    BaseModel, Pydantic/stdlib dataclass, and TypedDict fields, stopping at scalars,
    collections, and unions.
    """
    if not is_supported_nested_kind(schema):
        return
    for field in _iter_schema_fields(schema):
        if is_supported_nested_kind(field.field_type) and isinstance(field.field_type, type):
            yield NestedSchema(path=field.path, schema=field.field_type)


def leaf_paths(table: FieldAnnotations) -> frozenset[str]:
    """Return path-table keys with no descendant key, identifying bindable leaves (ADR 0026, 0027)."""
    ancestors: frozenset[str] = ancestor_paths(table)
    return frozenset(key for key in table if key not in ancestors)


def build_path_table(schema: type[object]) -> FieldAnnotations:
    """Build the dotted-path table for *schema* across all nested schema kinds (ADR 0026).

    Includes intermediate nested-model nodes alongside leaves; each value is an immutable
    tuple of Annotated extras for that path. Stops at scalars, collections, and unions.
    """
    return {field.path: field.extras for field in _iter_schema_fields(schema)}


def _iter_schema_fields(
    schema: object,
    prefix: str = "",
    active_ancestors: set[object] | None = None,
) -> Iterator[_SchemaField]:
    """Yield _SchemaField descriptors across nested schema kinds with cycle protection."""
    ancestors: set[object] = {schema} if active_ancestors is None else active_ancestors
    for field in _read_fields(schema):
        path: str = f"{prefix}.{field.path}" if prefix else field.path
        yield _SchemaField(path=path, field_type=field.field_type, extras=field.extras)
        if not is_supported_nested_kind(field.field_type) or field.field_type in ancestors:
            continue
        ancestors.add(field.field_type)
        try:
            yield from _iter_schema_fields(field.field_type, path, ancestors)
        finally:
            ancestors.discard(field.field_type)


def _is_secret_type(annotation: object) -> bool:
    """Report whether *annotation* resolves to a Pydantic Secret type (ADR 0055)."""
    if isinstance(annotation, type) and issubclass(annotation, _SECRET_TYPES):
        return True
    origin: object = get_origin(annotation)
    if origin is None:
        return False
    if origin is Annotated or origin is Required or origin is NotRequired:
        wrapped_args: tuple[object, ...] = get_args(annotation)
        return bool(wrapped_args) and _is_secret_type(wrapped_args[0])
    if origin is _TYPING_UNION or origin is types.UnionType:
        union_args: tuple[object, ...] = get_args(annotation)
        return any(_is_secret_type(arg) for arg in union_args)
    return isinstance(origin, type) and issubclass(origin, _SECRET_TYPES)


def _read_fields(schema: object) -> Iterator[_SchemaField]:
    """Yield immediate field descriptors for a BaseModel, Pydantic dataclass, dataclass, or TypedDict."""
    if is_base_model(schema):
        yield from _read_field_infos(schema.model_fields)
        return
    if is_pydantic_dataclass_type(schema):
        yield from _read_field_infos(_pydantic_dataclass_fields(schema))
        return
    yield from _read_type_hint_fields(schema)


def _pydantic_dataclass_fields(schema: object) -> dict[str, FieldInfo]:
    """Extract and validate __pydantic_fields__ from a Pydantic dataclass type."""
    raw_fields: object = getattr(schema, "__pydantic_fields__", None)
    schema_name: str = getattr(schema, "__name__", repr(schema))
    if not is_object_mapping(raw_fields):
        raise SchemaError(f"Pydantic dataclass {schema_name} does not expose a __pydantic_fields__ mapping")
    validated: dict[str, FieldInfo] = {}
    for name, field_info in raw_fields.items():
        if not isinstance(name, str) or not isinstance(field_info, FieldInfo):
            raise SchemaError(
                f"Pydantic dataclass {schema_name} exposed invalid __pydantic_fields__ entry for {name!r}",
            )
        validated[name] = field_info
    return validated


def _read_field_infos(fields: Mapping[str, FieldInfo]) -> Iterator[_SchemaField]:
    """Yield _SchemaField descriptors from Pydantic FieldInfo entries."""
    for name, field_info in fields.items():
        yield _SchemaField(path=name, field_type=field_info.annotation, extras=tuple(field_info.metadata))


def _read_type_hint_fields(schema: object) -> Iterator[_SchemaField]:
    """Yield _SchemaField descriptors via typing.get_type_hints, raising SchemaError on unresolved refs."""
    try:
        hints: dict[str, object] = get_type_hints(schema, include_extras=True)
    except NameError as error:
        schema_name: str = getattr(schema, "__name__", repr(schema))
        raise SchemaError(
            f"could not resolve type hints for schema {schema_name}: unresolved forward reference {error.name!r}",
        ) from error
    for name, hint in hints.items():
        unwrapped: _UnwrappedType = _unwrap_field_type(hint)
        yield _SchemaField(path=name, field_type=unwrapped.field_type, extras=unwrapped.extras)


def _unwrap_field_type(hint: object) -> _UnwrappedType:
    """Strip Annotated (collecting extras) and Required/NotRequired wrappers in any order."""
    origin: object = get_origin(hint)
    args: tuple[object, ...] = get_args(hint)
    if not args:
        return _UnwrappedType(field_type=hint, extras=())
    if origin is Annotated:
        inner: _UnwrappedType = _unwrap_field_type(args[0])
        return _UnwrappedType(field_type=inner.field_type, extras=(*inner.extras, *args[1:]))
    if origin is Required or origin is NotRequired:
        return _unwrap_field_type(args[0])
    return _UnwrappedType(field_type=hint, extras=())
