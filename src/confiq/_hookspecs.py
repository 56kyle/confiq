"""Pluggy hookspecs and plugin manager factory for confiq."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import cast

import pluggy

from confiq.adapter._dataclass import DataclassAdapter
from confiq.adapter._kinds import is_pydantic_schema
from confiq.adapter._kinds import is_stdlib_dataclass
from confiq.adapter._kinds import is_typed_dict
from confiq.adapter._pydantic import PydanticAdapter
from confiq.adapter._schemaless import SchemalessAdapter
from confiq.adapter._typeddict import TypedDictAdapter
from confiq.exceptions import SchemaError


if TYPE_CHECKING:
    from confiq._types import Plugins
    from confiq.adapter._schema_adapter import SchemaAdapter


hookspec: pluggy.HookspecMarker = pluggy.HookspecMarker("confiq")
hookimpl: pluggy.HookimplMarker = pluggy.HookimplMarker("confiq")


class ConfiqSpec:
    """Hookspecs for confiq's plugin surface."""

    @hookspec(firstresult=True)
    def confiq_get_schema_adapter(
        self,
        schema: type[Any] | None,  # pyright: ignore[reportUnusedParameter]  # pluggy matches hookspec parameter names by exact signature
    ) -> SchemaAdapter[Any] | None:
        """Return a SchemaAdapter claiming *schema*, or None to decline (ADR 0030)."""
        ...


class _BuiltinAdapters:
    """Built-in adapter resolution with positive, mutually-exclusive detection (ADR 0030)."""

    @hookimpl
    def confiq_get_schema_adapter(self, schema: type[Any] | None) -> SchemaAdapter[Any] | None:
        """Claim a built-in schema kind, or return None for an unclaimed schema."""
        if schema is None:
            return SchemalessAdapter()
        if is_pydantic_schema(schema):
            return PydanticAdapter(schema)
        if is_stdlib_dataclass(schema):
            return DataclassAdapter(schema)
        if is_typed_dict(schema):
            return TypedDictAdapter(schema)
        return None


def make_plugin_manager(extra_plugins: Plugins = ()) -> pluggy.PluginManager:
    """Build the confiq plugin manager with built-ins first and extra plugins last (ADR 0030).

    Under pluggy's LIFO call order, registering built-ins first and *extra_plugins* last
    means user plugins run first and can override any built-in adapter.
    """
    manager: pluggy.PluginManager = pluggy.PluginManager("confiq")
    manager.add_hookspecs(ConfiqSpec)
    _ = manager.register(_BuiltinAdapters())
    for plugin in extra_plugins:
        _ = manager.register(plugin)
    return manager


def resolve_schema_adapter(manager: pluggy.PluginManager, schema: type[Any] | None) -> SchemaAdapter[Any]:
    """Run the resolution hook and raise SchemaError if no adapter claims *schema* (ADR 0030)."""
    adapter: SchemaAdapter[Any] | None = cast(
        "SchemaAdapter[Any] | None",
        manager.hook.confiq_get_schema_adapter(schema=schema),
    )
    if adapter is None:
        raise SchemaError(f"no schema adapter claims schema type {schema!r}")
    return adapter
