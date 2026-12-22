"""Unit tests pinning the loading surface (`confiq._load`).

Covers the ResolutionSpec bundle, ResolutionSpec.with_overrides/with_sources,
and load()'s dispatch and guards. End-to-end resolver behaviour is pinned in
the integration suite.
"""

from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError
from typing import TYPE_CHECKING

import pytest

from confiq import Explanation
from confiq import MemorySource
from confiq import ResolutionSpec
from confiq import explain
from confiq import explain_async
from confiq import load
from confiq import load_async
from confiq._load import _OVERRIDES_SOURCE_NAME
from confiq.exceptions import ConfiqError
from tests.helpers import AsyncMemorySource
from tests.helpers import SinglePort


if TYPE_CHECKING:
    from collections.abc import Callable


def test_resolution_spec_is_frozen() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    with pytest.raises(FrozenInstanceError):
        spec.schema = None  # pyright: ignore[reportAttributeAccessIssue]  # asserting the frozen guard fires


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


def test_resolution_spec_schemaless_leaves_schema_none() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    assert spec.schema is None


def test_resolution_spec_schemaless_coerces_sources_to_tuple() -> None:
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})])

    assert isinstance(spec.sources, tuple)


def test_resolution_spec_schemaless_carries_profile_and_plugins() -> None:
    plugin = object()
    spec = ResolutionSpec.schemaless([MemorySource({"port": 1})], profile="prod", plugins=(plugin,))

    assert spec.profile == "prod"
    assert spec.plugins == (plugin,)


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


def test_load_with_spec_form_routes_through_resolve() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 8080}),))

    result: SinglePort = load(spec)

    assert isinstance(result, SinglePort)
    assert result.port == 8080


def test_load_and_explain_accept_keyword_spec_across_sync_and_async() -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 8080}),))

    sync_result: SinglePort = load(spec=spec)
    async_result: SinglePort = asyncio.run(load_async(spec=spec))
    sync_explanation: Explanation[SinglePort] = explain(spec=spec)
    async_explanation: Explanation[SinglePort] = asyncio.run(explain_async(spec=spec))

    assert sync_result == SinglePort(port=8080)
    assert async_result == SinglePort(port=8080)
    assert sync_explanation.value == SinglePort(port=8080)
    assert async_explanation.value == SinglePort(port=8080)


def test_load_with_convenience_positional_sources_routes_through_resolve() -> None:
    result = load(SinglePort, [MemorySource({"port": 8080})])

    assert isinstance(result, SinglePort)
    assert result.port == 8080


def test_load_with_convenience_keyword_sources_routes_through_resolve() -> None:
    result = load(SinglePort, sources=[MemorySource({"port": 8080})])

    assert isinstance(result, SinglePort)
    assert result.port == 8080


@pytest.mark.parametrize(
    "misuse",
    [
        pytest.param(lambda spec: load(spec, sources=[MemorySource({"port": 2})]), id="positional-sources"),
        pytest.param(lambda spec: load(spec, profile="prod"), id="positional-profile"),  # pyright: ignore[reportCallIssue]  # spec form takes the spec alone; guard under test
        pytest.param(lambda spec: load(spec, plugins=(object(),)), id="positional-plugins"),  # pyright: ignore[reportCallIssue]  # spec form takes the spec alone; guard under test
        pytest.param(lambda spec: load(spec=spec, sources=[MemorySource({"port": 2})]), id="keyword-sources"),  # pyright: ignore[reportCallIssue]  # spec form takes the spec alone; guard under test
        pytest.param(lambda spec: load(spec=spec, profile="prod"), id="keyword-profile"),  # pyright: ignore[reportCallIssue]  # spec form takes the spec alone; guard under test
        pytest.param(lambda spec: load(spec=spec, plugins=(object(),)), id="keyword-plugins"),  # pyright: ignore[reportCallIssue]  # spec form takes the spec alone; guard under test
        pytest.param(lambda spec: load(spec, spec=spec), id="both-positional-and-keyword-spec"),  # pyright: ignore[reportCallIssue]  # cannot pass spec twice; guard under test
        pytest.param(lambda spec: load(SinglePort, [MemorySource({"port": 2})], spec=spec), id="both-schema-and-spec"),  # pyright: ignore[reportCallIssue]  # cannot mix forms; guard under test
        pytest.param(lambda _spec: load(), id="missing-all-args"),  # pyright: ignore[reportCallIssue]  # requires spec or schema/sources; guard under test
        pytest.param(lambda _spec: load(spec="not-a-spec"), id="non-spec-keyword"),  # pyright: ignore[reportArgumentType]  # runtime guard under test
    ],
)
def test_load_with_spec_and_extra_argument_raises_type_error(
    misuse: Callable[[ResolutionSpec[SinglePort]], object],
) -> None:
    spec = ResolutionSpec(SinglePort, (MemorySource({"port": 1}),))

    with pytest.raises(TypeError):
        misuse(spec)


def test_load_with_convenience_form_missing_sources_raises_type_error_naming_sources() -> None:
    with pytest.raises(TypeError, match="sources"):
        load(SinglePort)  # pyright: ignore[reportArgumentType]  # convenience form requires sources; guard under test


def test_load_with_async_only_source_refuses_pointing_to_load_async() -> None:
    with pytest.raises(ConfiqError) as exc_info:
        load(SinglePort, [AsyncMemorySource(name="vault")])  # pyright: ignore[reportCallIssue, reportArgumentType]  # async-only source deliberately violates SyncSource to exercise the guard

    message = str(exc_info.value)
    assert "vault" in message
    assert "load_async" in message
