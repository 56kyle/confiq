"""Module containing the shared schema path-table builder for the confiq adapter layer."""

from __future__ import annotations

import types
from collections.abc import Iterator
from collections.abc import Mapping
from typing import Annotated
from typing import Any
from typing import Union
from typing import cast
from typing import get_args
from typing import get_origin
from typing import get_type_hints

from pydantic import Secret
from pydantic import SecretBytes
from pydantic import SecretStr
from pydantic.dataclasses import is_pydantic_dataclass
from pydantic.fields import FieldInfo
from typing_extensions import NotRequired
from typing_extensions import Required

from confiq._types import FieldAnnotations
from confiq.adapter._kinds import is_base_model
from confiq.adapter._kinds import is_supported_nested_kind
from confiq.exceptions import SchemaError


_SECRET_TYPES: tuple[type[Any], ...] = (Secret, SecretStr, SecretBytes)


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
    found: set[str] = set()
    _walk_secrets(schema, "", found, set())
    return frozenset(found)


def iter_nested_schemas(schema: type[Any]) -> Iterator[tuple[str, type[Any]]]:
    """Yield (dotted_path, nested_schema) for every reachable nested schema struct (ADR 0026, 0057).

    Follows the same fixed-path recursion boundary as build_path_table (nested BaseModel,
    pydantic/stdlib dataclass, and TypedDict; stops at scalars, collections, and unions),
    with cycle protection.
    """
    if not is_supported_nested_kind(schema):
        return
    yield from _walk_nested_schemas(schema, "", {schema})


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
    """Builds the dotted-path table for a schema, recursing through nested schema kinds (ADR 0026).

    Keys are dotted paths from the schema root, including intermediate nested-model nodes;
    values are the list of Annotated extras for that path (empty when the field is not
    Annotated). Recursion stops at scalars, collections, and unions — those contribute a
    single leaf entry and no per-element paths. Each nested type is dispatched by its own
    kind, so a pydantic model nesting a stdlib dataclass reads each subtree correctly.
    """
    table: dict[str, list[Any]] = {}
    _walk(schema, "", table)
    return table


def _walk(schema: object, prefix: str, table: dict[str, list[Any]]) -> None:
    for name, field_type, extras in _read_fields(schema):
        path: str = f"{prefix}.{name}" if prefix else name
        table[path] = extras
        if is_supported_nested_kind(field_type):
            _walk(field_type, path, table)


def _walk_secrets(schema: object, prefix: str, found: set[str], seen: set[object]) -> None:
    if schema in seen:
        return
    seen.add(schema)
    try:
        for name, field_type, _extras in _read_fields(schema):
            path: str = f"{prefix}.{name}" if prefix else name
            if _is_secret_type(field_type):
                found.add(path)
            elif is_supported_nested_kind(field_type):
                _walk_secrets(field_type, path, found, seen)
    finally:
        seen.discard(schema)


def _walk_nested_schemas(
    schema: object,
    prefix: str,
    seen: set[object],
) -> Iterator[tuple[str, type[Any]]]:
    for name, field_type, _extras in _read_fields(schema):
        path: str = f"{prefix}.{name}" if prefix else name
        if is_supported_nested_kind(field_type) and isinstance(field_type, type):
            yield path, field_type
            if field_type not in seen:
                seen.add(field_type)
                try:
                    yield from _walk_nested_schemas(field_type, path, seen)
                finally:
                    seen.discard(field_type)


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
    if origin is Union or origin is types.UnionType:
        union_args: tuple[object, ...] = get_args(annotation)
        return any(_is_secret_type(arg) for arg in union_args)
    return isinstance(origin, type) and issubclass(origin, _SECRET_TYPES)


def _read_fields(schema: object) -> Iterator[tuple[str, object, list[Any]]]:
    if is_base_model(schema):
        yield from _read_field_infos(schema.model_fields)
    elif isinstance(schema, type) and is_pydantic_dataclass(schema):
        yield from _read_field_infos(schema.__pydantic_fields__)
    else:
        yield from _read_type_hint_fields(schema)


def _read_field_infos(fields: Mapping[str, FieldInfo]) -> Iterator[tuple[str, object, list[Any]]]:
    for name, info in fields.items():
        yield name, info.annotation, list(info.metadata)


def _read_type_hint_fields(schema: object) -> Iterator[tuple[str, object, list[Any]]]:
    try:
        hints: dict[str, object] = get_type_hints(schema, include_extras=True)
    except NameError as exc:
        schema_name: str = getattr(schema, "__name__", repr(schema))
        raise SchemaError(
            f"could not resolve type hints for schema {schema_name}: unresolved forward reference {exc.name!r}",
        ) from exc
    for name, hint in hints.items():
        field_type, extras = _unwrap_field_type(hint)
        yield name, field_type, extras


def _unwrap_field_type(hint: object) -> tuple[object, list[Any]]:
    """Strips Annotated (collecting extras) and Required/NotRequired wrappers in any order."""
    extras: list[Any] = []
    while True:
        origin: object = get_origin(hint)
        hint: object
        if origin is Annotated:
            args: tuple[object, ...] = get_args(hint)
            extras: list[Any] = list(args[1:]) + extras
            hint: object = args[0]
        elif origin is Required or origin is NotRequired:
            hint: object = cast("object", get_args(hint)[0])
        else:
            return hint, extras
