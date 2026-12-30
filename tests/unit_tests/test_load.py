"""Unit tests pinning the loading surface (`confiq._load`).

Covers the ResolutionSpec bundle, ResolutionSpec.with_overrides/with_sources,
spec execution methods, and the top-level convenience entry points. End-to-end
resolver behaviour is pinned in the integration suite.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import FrozenInstanceError
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from confiq import Explanation
from confiq import MemorySource
from confiq import ResolutionSpec
from confiq import SchemalessConfig
from confiq import explain
from confiq import explain_async
from confiq import load
from confiq import load_async
from confiq._load import _OVERRIDES_SOURCE_NAME
from confiq.exceptions import AsyncRequiredError
from tests.helpers import AsyncMemorySource
from tests.helpers import SinglePort


if TYPE_CHECKING:
    from collections.abc import Callable


def test_resolution_spec_is_frozen() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    with pytest.raises(FrozenInstanceError):
        spec.schema = SchemalessConfig  # pyright: ignore[reportAttributeAccessIssue]  # asserting the frozen guard fires


def test_resolution_spec_coerces_sources_to_tuple() -> None:
    spec = ResolutionSpec(SinglePort, [MemorySource({"port": 1})])

    assert isinstance(spec.sources, tuple)


def test_resolution_spec_does_not_alias_the_passed_source_list() -> None:
    sources = [MemorySource({"port": 1})]
    spec = ResolutionSpec(SinglePort, sources)

    sources.append(MemorySource({"port": 2}))

    assert len(spec.sources) == 1


def test_resolution_spec_defaults_profile_and_plugins() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    assert spec.profile is None
    assert spec.plugins == ()


def test_resolution_spec_coerces_plugins_to_tuple_without_aliasing() -> None:
    plugins_list = [object()]
    spec = ResolutionSpec(SinglePort, [MemorySource({"port": 1})], plugins=plugins_list)  # pyright: ignore[reportArgumentType]  # exercising runtime coercion

    plugins_list.append(object())

    assert isinstance(spec.plugins, tuple)
    assert len(spec.plugins) == 1


def test_resolution_spec_schemaless_sets_schema_to_schemaless_config() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    assert spec.schema is SchemalessConfig


def test_resolution_spec_direct_schemaless_config_matches_schemaless_factory() -> None:
    sources = [MemorySource({"a": {"b": 5}})]
    direct: ResolutionSpec[SchemalessConfig] = ResolutionSpec(SchemalessConfig, sources)

    assert direct == ResolutionSpec.schemaless(sources)
    assert direct.load()["a"]["b"] == 5
    assert direct.explain().value["a"]["b"] == 5


def test_resolution_spec_schemaless_coerces_sources_to_tuple() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    assert isinstance(spec.sources, tuple)


def test_resolution_spec_schemaless_carries_profile_and_plugins() -> None:
    plugin = object()
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})], profile="prod", plugins=(plugin,))

    assert spec.profile == "prod"
    assert spec.plugins == (plugin,)


def test_resolution_spec_rejects_none_schema_pointing_to_schemaless() -> None:
    with pytest.raises(TypeError, match=r"ResolutionSpec\(\).*SchemalessConfig.*ResolutionSpec\.schemaless\(\)"):
        _ = ResolutionSpec(None, [MemorySource({"port": 1})])  # pyright: ignore[reportArgumentType]  # exercising runtime guard


@pytest.mark.parametrize(
    ("entry_name", "invoke"),
    [
        pytest.param("load()", lambda: load(None, [MemorySource({"port": 1})]), id="load"),  # pyright: ignore[reportArgumentType]  # exercising runtime guard
        pytest.param(
            "load_async()", lambda: asyncio.run(load_async(None, [MemorySource({"port": 1})])), id="load_async"
        ),  # pyright: ignore[reportArgumentType]  # exercising runtime guard
        pytest.param("explain()", lambda: explain(None, [MemorySource({"port": 1})]), id="explain"),  # pyright: ignore[reportArgumentType]  # exercising runtime guard
        pytest.param(
            "explain_async()", lambda: asyncio.run(explain_async(None, [MemorySource({"port": 1})])), id="explain_async"
        ),  # pyright: ignore[reportArgumentType]  # exercising runtime guard
    ],
)
def test_convenience_entry_points_reject_none_schema_naming_caller(
    entry_name: str,
    invoke: Callable[[], object],
) -> None:
    with pytest.raises(TypeError, match=rf"{re.escape(entry_name)}.*SchemalessConfig"):
        _ = invoke()


@pytest.mark.parametrize(
    "bad_plugins",
    [
        pytest.param("plugin", id="bare-str"),
        pytest.param(b"plugin", id="bare-bytes"),
        pytest.param(object(), id="non-iterable"),
    ],
)
def test_resolution_spec_rejects_invalid_plugins_with_type_error(bad_plugins: object) -> None:
    with pytest.raises(TypeError, match=r"expected a sequence of plugins"):
        _ = ResolutionSpec(SinglePort, [MemorySource({"port": 1})], plugins=bad_plugins)  # pyright: ignore[reportArgumentType]  # exercising runtime plugins guard


@pytest.mark.parametrize(
    "bad_profile",
    [
        pytest.param(123, id="int"),
        pytest.param(["prod"], id="list"),
    ],
)
def test_resolution_spec_rejects_non_str_profile_with_type_error(bad_profile: object) -> None:
    with pytest.raises(TypeError, match=r"expected profile to be str or None"):
        _ = ResolutionSpec(SinglePort, [MemorySource({"port": 1})], profile=bad_profile)  # pyright: ignore[reportArgumentType]  # exercising runtime profile guard


def test_resolution_spec_rejects_non_type_schema() -> None:
    with pytest.raises(TypeError, match=r"ResolutionSpec\(\) expected a schema type, got SinglePort"):
        _ = ResolutionSpec(SinglePort(port=1), [MemorySource({"port": 1})])  # pyright: ignore[reportArgumentType]  # exercising runtime schema-type guard


@pytest.mark.parametrize(
    "bad_sources",
    [
        pytest.param("config.toml", id="bare-str"),
        pytest.param(b"config.toml", id="bare-bytes"),
        pytest.param(MemorySource({"port": 1}), id="single-source-not-sequence"),
        pytest.param(["config.toml"], id="str-element"),
        pytest.param([{"port": 1}], id="dict-element"),
    ],
)
def test_resolution_spec_rejects_invalid_sources_with_type_error(bad_sources: object) -> None:
    with pytest.raises(TypeError):
        _ = ResolutionSpec(SinglePort, bad_sources)  # pyright: ignore[reportArgumentType]  # exercising runtime sources guard


def test_resolution_spec_schemaless_with_sources_and_with_overrides_preserve_schemaless() -> None:
    base = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    extended = base.with_sources(MemorySource({"host": "db"}))
    overridden = extended.with_overrides({"port": 2})

    assert extended.schema is SchemalessConfig
    assert overridden.schema is SchemalessConfig
    assert overridden.load()["port"] == 2
    assert overridden.load()["host"] == "db"


def test_dataclasses_replace_works_on_schemaless_spec() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    replaced = replace(spec, profile="prod")

    assert replaced.schema is SchemalessConfig
    assert replaced.profile == "prod"


def test_resolution_spec_with_overrides_returns_a_new_spec_leaving_original_unchanged() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    spliced = base.with_overrides({"port": 2})

    assert spliced is not base
    assert len(base.sources) == 1


def test_resolution_spec_with_overrides_appends_one_source_at_highest_precedence() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}, name="base"),))

    spliced = base.with_overrides({"port": 2})

    assert len(spliced.sources) == 2
    assert spliced.sources[-1].name == _OVERRIDES_SOURCE_NAME


def test_resolution_spec_with_overrides_appended_source_carries_the_overrides() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    spliced = base.with_overrides({"port": 2})

    appended = spliced.sources[-1]
    assert isinstance(appended, MemorySource)
    assert appended.fetch() == {"port": 2}


def test_resolution_spec_with_overrides_expands_top_level_dotted_keys() -> None:
    base = ResolutionSpec.schemaless(
        [MemorySource({"database": {"host": "base", "port": 5432}, "labels": {"a.b": "1"}})],
    )

    spliced = base.with_overrides({"database.host": "override", "labels": {"c.d": "2"}})
    loaded = spliced.load()

    assert loaded["database"] == {"host": "override", "port": 5432}
    assert loaded["labels"] == {"a.b": "1", "c.d": "2"}


def test_resolution_spec_with_overrides_rejects_conflicting_dotted_keys() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    with pytest.raises(ValueError, match="conflicting override entries"):
        _ = base.with_overrides({"database": {"host": "a"}, "database.host": "b"})


def test_resolution_spec_with_overrides_preserves_schema_profile_and_plugins() -> None:
    plugin = object()
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),), profile="prod", plugins=(plugin,))

    spliced = base.with_overrides({"port": 2})

    assert spliced.schema is SinglePort
    assert spliced.profile == "prod"
    assert spliced.plugins == (plugin,)


def test_resolution_spec_with_sources_appends_in_order_leaving_original_unchanged() -> None:
    first = MemorySource({"port": 1}, name="first")
    second = MemorySource({"port": 2}, name="second")
    third = MemorySource({"port": 3}, name="third")
    plugin = object()
    base = ResolutionSpec(SinglePort, [first], profile="prod", plugins=(plugin,))

    extended = base.with_sources(second, third)

    assert extended is not base
    assert base.sources == (first,)
    assert extended.sources == (first, second, third)
    assert extended.schema is SinglePort
    assert extended.profile == "prod"
    assert extended.plugins == (plugin,)


def test_resolution_spec_with_sources_empty_returns_self() -> None:
    base = ResolutionSpec(SinglePort, [MemorySource({"port": 1})])

    assert base.with_sources() is base


def test_resolution_spec_load_resolves_synchronously() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 8080}),))

    result: SinglePort = spec.load()

    assert result == SinglePort(port=8080)


def test_resolution_spec_load_async_resolves_asynchronously() -> None:
    spec = ResolutionSpec(SinglePort, (AsyncMemorySource({"port": 8080}),))

    result: SinglePort = asyncio.run(spec.load_async())

    assert result == SinglePort(port=8080)


def test_resolution_spec_explain_returns_explanation() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 8080}),))

    explanation: Explanation[SinglePort] = spec.explain()

    assert explanation.value == SinglePort(port=8080)


def test_resolution_spec_explain_async_returns_explanation() -> None:
    spec = ResolutionSpec(SinglePort, (AsyncMemorySource({"port": 8080}),))

    explanation: Explanation[SinglePort] = asyncio.run(spec.explain_async())

    assert explanation.value == SinglePort(port=8080)


def test_resolution_spec_chains_with_overrides_into_load() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}, name="base"),))

    overridden: SinglePort = base.with_overrides({"port": 2}).load()

    assert overridden == SinglePort(port=2)


def test_resolution_spec_chains_with_sources_into_load() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}, name="base"),))

    extended: SinglePort = base.with_sources(MemorySource({"port": 3}, name="extra")).load()

    assert extended == SinglePort(port=3)


def test_resolution_spec_schemaless_load_returns_schemaless_config() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"a": {"b": 5}})])

    loaded: SchemalessConfig = spec.load()

    assert isinstance(loaded, SchemalessConfig)
    assert loaded["a"]["b"] == 5


def test_resolution_spec_schemaless_explain_returns_schemaless_explanation() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"a": {"b": 5}})])

    explained: Explanation[SchemalessConfig] = spec.explain()

    assert isinstance(explained.value, SchemalessConfig)
    assert explained.value["a"]["b"] == 5


def test_resolution_spec_schemaless_explain_async_returns_schemaless_explanation() -> None:
    spec = ResolutionSpec.schemaless([AsyncMemorySource({"a": {"b": 5}})])

    explained: Explanation[SchemalessConfig] = asyncio.run(spec.explain_async())

    assert isinstance(explained.value, SchemalessConfig)
    assert explained.value["a"]["b"] == 5


def test_load_with_convenience_positional_sources_routes_through_resolve() -> None:
    result: SinglePort = load(SinglePort, [MemorySource({"port": 8080})])

    assert isinstance(result, SinglePort)
    assert result.port == 8080


def test_load_with_convenience_keyword_arguments_routes_through_resolve() -> None:
    result: SinglePort = load(schema=SinglePort, sources=[MemorySource({"port": 8080})])

    assert isinstance(result, SinglePort)
    assert result.port == 8080


def test_load_async_convenience_form_routes_through_resolve_async() -> None:
    result: SinglePort = asyncio.run(load_async(SinglePort, [AsyncMemorySource({"port": 8080})]))

    assert result == SinglePort(port=8080)


def test_explain_convenience_form_routes_through_resolver() -> None:
    sync_exp: Explanation[SinglePort] = explain(SinglePort, [MemorySource({"port": 8080})])

    assert sync_exp.value == SinglePort(port=8080)


def test_explain_async_convenience_form_routes_through_resolver() -> None:
    async_exp: Explanation[SinglePort] = asyncio.run(
        explain_async(SinglePort, [AsyncMemorySource({"port": 8080})]),
    )

    assert async_exp.value == SinglePort(port=8080)


def test_load_with_async_only_source_refuses_pointing_to_load_async() -> None:
    with pytest.raises(AsyncRequiredError) as exc_info:
        load(SinglePort, [AsyncMemorySource(name="vault")])  # pyright: ignore[reportArgumentType]  # async-only source deliberately violates SyncSource to exercise the guard

    message = str(exc_info.value)
    assert "vault" in message
    assert "load_async()" in message
    assert "spec.load_async()" not in message


def test_resolution_spec_load_with_async_only_source_points_to_spec_load_async() -> None:
    spec = ResolutionSpec(SinglePort, [AsyncMemorySource(name="vault")])

    with pytest.raises(AsyncRequiredError) as exc_info:
        _ = spec.load()

    message = str(exc_info.value)
    assert "vault" in message
    assert "spec.load_async()" in message


def test_resolution_spec_explain_with_async_only_source_points_to_spec_explain_async() -> None:
    spec = ResolutionSpec(SinglePort, [AsyncMemorySource(name="vault")])

    with pytest.raises(AsyncRequiredError) as exc_info:
        _ = spec.explain()

    message = str(exc_info.value)
    assert "vault" in message
    assert "spec.explain_async()" in message


def test_public_namespace_exports_focus_root_and_route_extension_types_to_subpackages() -> None:
    import confiq
    import confiq.plugins
    import confiq.source

    assert {
        "AsyncRequiredError",
        "OverrideScope",
        "SecretDirSource",
        "Source",
        "SyncCapableSource",
        "SyncSource",
        "AsyncSource",
        "UnboundConfigError",
    }.issubset(set(confiq.__all__))
    assert {
        "context",
        "hookimpl",
        "Plugins",
        "FetchedEntry",
        "FieldAnnotations",
        "Provenance",
        "CommandContext",
    }.isdisjoint(set(confiq.__all__))
    assert not hasattr(confiq, "context")
    assert {
        "ConfiqSpec",
        "FetchedEntry",
        "FieldAnnotations",
        "Plugins",
        "Provenance",
        "SchemaAdapter",
        "hookimpl",
    } == set(confiq.plugins.__all__)
    assert {"AliasedSource", "CommandContext", "SecretDirSource", "SyncCapableSource"}.issubset(
        set(confiq.source.__all__)
    )
