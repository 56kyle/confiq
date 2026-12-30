"""Integration tests pinning the synchronous load surface (`confiq._load.load`).

These drive load() end-to-end through the real resolver: dispatch equivalence, precedence,
schemaless, profile threading, ResolutionSpec.with_overrides(), and error taxonomy preservation.
"""

from __future__ import annotations

import pytest

from confiq import MemorySource
from confiq import ResolutionSpec
from confiq import SchemalessConfig
from confiq import load
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from tests.helpers import AsyncMemorySource
from tests.helpers import DbConfig
from tests.helpers import SinglePort


def test_load_convenience_and_spec_method_produce_identical_instances() -> None:
    sources = [MemorySource({"host": "localhost", "port": 5432})]

    convenience = load(DbConfig, sources)
    spec_form = ResolutionSpec(DbConfig, sources).load()

    assert convenience == spec_form


def test_load_with_multiple_sources_lets_highest_precedence_win() -> None:
    low = MemorySource({"port": 1}, name="low")
    high = MemorySource({"port": 2}, name="high")

    result = load(SinglePort, [low, high])

    assert isinstance(result, SinglePort)
    assert result.port == 2


def test_load_with_schemaless_config_returns_schemaless_config_with_nested_subscript() -> None:
    result = load(SchemalessConfig, [MemorySource({"a": {"b": 5}})])

    assert isinstance(result, SchemalessConfig)
    assert result["a"]["b"] == 5


def test_load_with_schemaless_spec_returns_schemaless_config_with_nested_subscript() -> None:
    result = ResolutionSpec.schemaless([MemorySource({"a": {"b": 5}})]).load()

    assert isinstance(result, SchemalessConfig)
    assert result["a"]["b"] == 5


def test_load_with_matching_profile_includes_profiled_source() -> None:
    unprofiled = MemorySource({"port": 1}, name="base")
    profiled = MemorySource({"port": 99}, name="prod-src", profile="prod")

    result = load(SinglePort, [unprofiled, profiled], profile="prod")

    assert isinstance(result, SinglePort)
    assert result.port == 99


def test_load_with_mismatched_profile_excludes_profiled_source() -> None:
    unprofiled = MemorySource({"port": 1}, name="base")
    profiled = MemorySource({"port": 99}, name="prod-src", profile="prod")

    result = load(SinglePort, [unprofiled, profiled], profile="dev")

    assert isinstance(result, SinglePort)
    assert result.port == 1


def test_load_with_profile_none_excludes_profiled_sources_without_fetching() -> None:
    class _UnfetchedProdSource:
        name: str = "prod-only"
        profile: str | None = "prod"

        def fetch(self) -> dict[str, int]:
            raise AssertionError("profile-tagged source must not be fetched when profile is None")

    unprofiled = MemorySource({"port": 1}, name="base")

    result = load(SinglePort, [unprofiled, _UnfetchedProdSource()])

    assert isinstance(result, SinglePort)
    assert result.port == 1


def test_load_with_overrides_splice_lets_override_win_over_base_sources() -> None:
    base = ResolutionSpec(SinglePort, (MemorySource({"port": 1}, name="base"),))

    result = base.with_overrides({"port": 2}).load()

    assert isinstance(result, SinglePort)
    assert result.port == 2


def test_load_with_invalid_field_raises_validation_error_naming_field_and_source() -> None:
    source = MemorySource({"host": "localhost", "port": "not-a-port"}, name="primary")

    with pytest.raises(ConfigValidationError) as exc_info:
        load(DbConfig, [source])

    error = exc_info.value
    assert error.field_path == "port"
    assert error.sources == ("primary",)
    assert "primary" in str(error)


def test_load_and_spec_load_skip_profile_excluded_async_source() -> None:
    base = MemorySource({"port": 1}, name="base")
    dev_async = AsyncMemorySource({"port": 99}, name="dev-vault", profile="dev")

    assert ResolutionSpec(SinglePort, [base, dev_async], profile="prod").load().port == 1
    assert ResolutionSpec(SinglePort, [base, dev_async]).load().port == 1
    assert load(SinglePort, [base, dev_async], profile="prod").port == 1  # pyright: ignore[reportArgumentType]  # exercising profile-filtered runtime sync guard


def test_load_and_spec_load_reject_matching_profile_async_source() -> None:
    base = MemorySource({"port": 1}, name="base")
    dev_async = AsyncMemorySource({"port": 99}, name="dev-vault", profile="dev")

    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*spec\.load_async\(\)"):
        _ = ResolutionSpec(SinglePort, [base, dev_async], profile="dev").load()
    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*load_async\(\)"):
        _ = load(SinglePort, [base, dev_async], profile="dev")  # pyright: ignore[reportArgumentType]  # exercising profile-filtered runtime sync guard


def test_load_rejects_non_str_profile_before_sync_source_check() -> None:
    untagged_async = AsyncMemorySource({"port": 99}, name="vault")

    with pytest.raises(TypeError, match=r"expected profile to be str or None"):
        _ = load(SinglePort, [untagged_async], profile=123)  # pyright: ignore[reportArgumentType]  # exercising profile guard before sync narrowing
