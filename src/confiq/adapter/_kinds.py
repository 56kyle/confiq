"""Schema-kind detection predicates for the adapter layer."""

from __future__ import annotations

import dataclasses
import typing
from typing import TypeGuard

import typing_extensions
from pydantic import BaseModel
from pydantic.dataclasses import is_pydantic_dataclass


def is_base_model(schema: object) -> TypeGuard[type[BaseModel]]:
    """Report whether *schema* is a Pydantic BaseModel subclass."""
    return isinstance(schema, type) and issubclass(schema, BaseModel)


def is_pydantic_dataclass_type(schema: object) -> bool:
    """Report whether *schema* is a Pydantic dataclass type."""
    return isinstance(schema, type) and is_pydantic_dataclass(schema)


def is_pydantic_schema(schema: object) -> bool:
    """Report whether *schema* is a Pydantic BaseModel subclass or Pydantic dataclass."""
    return is_base_model(schema) or is_pydantic_dataclass_type(schema)


def is_stdlib_dataclass(schema: object) -> bool:
    """Report whether *schema* is a stdlib dataclass and not a Pydantic dataclass."""
    return isinstance(schema, type) and dataclasses.is_dataclass(schema) and not is_pydantic_dataclass_type(schema)


def is_typed_dict(schema: object) -> bool:
    """Report whether *schema* is a TypedDict class from typing or typing_extensions."""
    return typing.is_typeddict(schema) or typing_extensions.is_typeddict(schema)


def is_supported_nested_kind(schema: object) -> bool:
    """Report whether *schema* is a schema kind the path table recurses into (ADR 0026)."""
    return is_pydantic_schema(schema) or is_stdlib_dataclass(schema) or is_typed_dict(schema)
