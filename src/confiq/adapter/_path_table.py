"""Module containing the shared schema path-table builder for the confiq adapter layer."""

from __future__ import annotations

import types
import typing
from typing import TYPE_CHECKING
from typing import Annotated
from typing import Any
from typing import cast
from typing import get_args
from typing import get_origin
from typing import get_type_hints

from pydantic import Secret
from pydantic import SecretBytes
from pydantic import SecretStr
from pydantic.dataclasses import is_pydantic_dataclass
from typing_extensions import NotRequired
from typing_extensions import Required

from confiq.adapter._kinds import is_base_model
from confiq.adapter._kinds import is_supported_nested_kind
from confiq.exceptions import SchemaError


if TYPE_CHECKING:
    from collections.abc import Iterator
    from collections.abc import Mapping

    from pydantic.fields import FieldInfo

    from confiq._types import FieldAnnotations


_SECRET_TYPES: tuple[type[Any], ...] = (Secret, SecretStr, SecretBytes)
# Optional[T] / typing.Union[A, B] still resolve get_origin() to typing.Union on Python 3.10+.
_TYPING_UNION: object = cast("object", getattr(typing, "Union"))  # noqa: B009  # avoids pyright reportDeprecated on typing.Union


def is_secret_value(value: object) -> bool:
    """Report whether a runtime value is an instance of a Pydantic Secret type (ADR 0055)."""
    return isinstance(value, _SECRET_TYPES)


def secret_paths(schema: type[Any] | None) -> frozenset[str]:
    """Return dotted paths whose field annotations use a Pydantic Secret type (ADR 0055).

    Detects SecretStr, SecretBytes, and Secret[T], including inside Optional/Union,
    Annotated, Required, and NotRequired wrappers. Returns an empty set for schemaless
    or non-built-in plugin schemas.
    """
    if schema is None or not is_supported_nested_kind(schema):
        return frozenset()
    return frozenset(
        path
        for path, field_type, _extras in _iter_schema_fields(schema)
        if _is_secret_type(field_type)
    )


def iter_nested_schemas(schema: type[Any]) -> Iterator[tuple[str, type[Any]]]:
    """Yield (dotted_path, nested_schema) for every reachable nested schema struct (ADR 0026, 0057).

    Follows the same fixed-path recursion boundary as build_path_table (nested BaseModel,
    pydantic/stdlib dataclass, and TypedDict; stops at scalars, collections, and unions),
    with cycle protection.
    """
    if not is_supported_nested_kind(schema):
        return
    for path, field_type, _extras in _iter_schema_fields(schema):
        if is_supported_nested_kind(field_type) and isinstance(field_type, type):
            yield path, field_type


def leaf_paths(table: FieldAnnotations) -> frozenset[str]:
    """Return the path-table keys with no descendant key: the bindable leaves (ADR 0026, 0027).

    Intermediate nested-model nodes are present in the table but are dotted prefixes of deeper
    keys, so they are excluded; only true leaves are bindable by CLI name convention or an
    explicit ConfigBind target.
    """
    keys: set[str] = set(table)
    return frozenset(
        key for key in keys if not any(other != key and other.startswith(f"{key}.") for other in keys)
    )


def build_path_table(schema: type[Any]) -> FieldAnnotations:
    """Build the dotted-path table for a schema, recursing through nested schema kinds (ADR 0026).

    Keys are dotted paths from the schema root, including intermediate nested-model nodes;
    values are the list of Annotated extras for that path (empty when the field is not
    Annotated). Recursion stops at scalars, collections, and unions - those contribute a
    single leaf entry and no per-element paths. Each nested type is dispatched by its own
    kind, so a pydantic model nesting a stdlib dataclass reads each subtree correctly.
    """
    return {path: extras for path, _field_type, extras in _iter_schema_fields(schema)}


def _iter_schema_fields(
    schema: object,
    prefix: str = "",
    active_ancestors: set[object] | None = None,
) -> Iterator[tuple[str, object, list[Any]]]:
    """Yield (dotted_path, field_type, annotated_extras) across nested schema kinds with cycle protection."""
    ancestors = {schema} if active_ancestors is None else active_ancestors
    for name, field_type, extras in _read_fields(schema):
        path = f"{prefix}.{name}" if prefix else name
        yield path, field_type, extras
        if not is_supported_nested_kind(field_type) or field_type in ancestors:
            continue
        ancestors.add(field_type)
        try:
            yield from _iter_schema_fields(field_type, path, ancestors)
        finally:
            ancestors.discard(field_type)


def _is_secret_type(annotation: object) -> bool:
    """Report whether a field annotation resolves to a Pydantic Secret type (ADR 0055)."""
    if isinstance(annotation, type) and issubclass(annotation, _SECRET_TYPES):
        return True
    origin: object = get_origin(annotation)
    if origin is None:
        return False
    if origin is Annotated or origin is Required or origin is NotRequired:
        args: tuple[object, ...] = get_args(annotation)
        return bool(args) and _is_secret_type(args[0])
    if origin is _TYPING_UNION or origin is types.UnionType:
        union_args: tuple[object, ...] = get_args(annotation)
        return any(_is_secret_type(arg) for arg in union_args)
    return isinstance(origin, type) and issubclass(origin, _SECRET_TYPES)


def _read_fields(schema: object) -> Iterator[tuple[str, object, list[Any]]]:
    if is_base_model(schema):
        yield from _read_field_infos(schema.model_fields)
        return
    if isinstance(schema, type) and is_pydantic_dataclass(schema):
        yield from _read_field_infos(schema.__pydantic_fields__)
        return
    yield from _read_type_hint_fields(schema)


def _read_field_infos(fields: Mapping[str, FieldInfo]) -> Iterator[tuple[str, object, list[Any]]]:
    for name, info in fields.items():
        yield name, info.annotation, list(info.metadata)


def _read_type_hint_fields(schema: object) -> Iterator[tuple[str, object, list[Any]]]:
    try:
        hints: dict[str, object] = get_type_hints(schema, include_extras=True)
    except NameError as error:
        schema_name: str = getattr(schema, "__name__", repr(schema))
        raise SchemaError(
            f"could not resolve type hints for schema {schema_name}: unresolved forward reference {error.name!r}",
        ) from error
    for name, hint in hints.items():
        field_type, extras = _unwrap_field_type(hint)
        yield name, field_type, extras


def _unwrap_field_type(hint: object) -> tuple[object, list[Any]]:
    """Strip Annotated (collecting extras) and Required/NotRequired wrappers in any order."""
    current = hint
    extras: list[Any] = []
    while True:
        origin: object = get_origin(current)
        if origin is Annotated:
            args: tuple[object, ...] = get_args(current)
            extras = [*args[1:], *extras]
            current = args[0]
        elif origin is Required or origin is NotRequired:
            current = cast("object", get_args(current)[0])
        else:
            return current, extras
