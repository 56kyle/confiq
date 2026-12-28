"""Plugin authoring surface and internal pipeline types for confiq extensions (ADR 0030, 0064)."""

from __future__ import annotations

from confiq._hookspecs import ConfiqSpec
from confiq._hookspecs import hookimpl
from confiq._merge import FetchedEntry
from confiq._types import FieldAnnotations
from confiq._types import Plugins
from confiq._types import Provenance
from confiq.adapter._schema_adapter import SchemaAdapter


__all__: list[str] = [
    "ConfiqSpec",
    "FetchedEntry",
    "FieldAnnotations",
    "Plugins",
    "Provenance",
    "SchemaAdapter",
    "hookimpl",
]
