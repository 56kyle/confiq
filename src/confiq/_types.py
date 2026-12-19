"""Shared domain type aliases used across confiq."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeAlias
from typing import TypeVar


T = TypeVar("T")

Provenance: TypeAlias = Mapping[str, str]
# Keyed by dotted field path — the schema path table key space (ADR 0026, 0060).
FieldAnnotations: TypeAlias = Mapping[str, tuple[object, ...]]
Plugins: TypeAlias = tuple[object, ...]
