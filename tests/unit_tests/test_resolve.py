"""Unit tests pinning resolver helpers (`confiq._resolve`)."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import pytest

from confiq import ArgparseSource
from confiq import MemorySource
from confiq import SchemalessConfig
from confiq._field import ConfigField
from confiq._resolve import _filter_by_profile
from confiq._resolve import _sources_for
from confiq._resolve import error_may_expose_secret
from confiq._resolve import parse_configured_fields
from confiq._resolve import require_source_sequence
from confiq._resolve import resolve
from confiq._resolve import resolve_async
from confiq._resolve import select_sync_sources
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ConfiqError
from confiq.exceptions import SchemaError
from confiq.exceptions import SourceError
from tests.helpers import AsyncMemorySource
from tests.helpers import DualSource


def test__filter_by_profile_with_none_drops_profiled_sources_and_keeps_untagged() -> None:
    plain = MemorySource({}, name="plain")
    prod = MemorySource({}, name="prod-scoped", profile="prod")
    dev = MemorySource({}, name="dev-scoped", profile="dev")
    empty = MemorySource({}, name="empty-scoped", profile="")

    assert _filter_by_profile([plain, prod, dev, empty], None) == [plain]


def test__filter_by_profile_with_empty_string_matches_only_untagged_and_empty_profile() -> None:
    plain = MemorySource({}, name="plain")
    prod = MemorySource({}, name="prod-scoped", profile="prod")
    empty = MemorySource({}, name="empty-scoped", profile="")

    assert _filter_by_profile([plain, prod, empty], "") == [plain, empty]


def test__filter_by_profile_with_profile_keeps_unset_and_matching_drops_mismatched() -> None:
    unset = MemorySource({}, name="unset")
    matching = MemorySource({}, name="matching", profile="prod")
    mismatched = MemorySource({}, name="mismatched", profile="dev")

    assert _filter_by_profile([unset, matching, mismatched], "prod") == [unset, matching]


def test_parse_configured_fields_only_source_skips_leaves_from_other_sources() -> None:
    coerced = parse_configured_fields(
        {"base_tag": "alpha", "overridden_tag": "beta"},
        {
            "base_tag": (ConfigField(parser=lambda raw: f"parsed:{raw}"),),
            "overridden_tag": (ConfigField(parser=lambda raw: f"parsed:{raw}"),),
        },
        {"base_tag": "base", "overridden_tag": "override"},
        only_source="override",
    )

    assert coerced == {"base_tag": "alpha", "overridden_tag": "parsed:beta"}


def test_parse_configured_fields_with_str_leaf_coerces_through_parser() -> None:
    coerced = parse_configured_fields({"port": "8080"}, {"port": (ConfigField(parser=int),)}, {})

    assert coerced == {"port": 8080}


def test_parse_configured_fields_with_non_str_leaf_passes_through_untouched() -> None:
    coerced = parse_configured_fields({"port": 8080}, {"port": (ConfigField(parser=int),)}, {})

    assert coerced == {"port": 8080}


def test_parse_configured_fields_with_absent_path_is_skipped() -> None:
    coerced = parse_configured_fields({}, {"port": (ConfigField(parser=int),)}, {})

    assert coerced == {}


def test_parse_configured_fields_with_nested_path_coerces_leaf() -> None:
    coerced = parse_configured_fields({"db": {"port": "5432"}}, {"db.port": (ConfigField(parser=int),)}, {})

    assert coerced == {"db": {"port": 5432}}


def test_parse_configured_fields_does_not_mutate_input_mapping() -> None:
    merged = {"db": {"port": "5432"}}

    parse_configured_fields(merged, {"db.port": (ConfigField(parser=int),)}, {})

    assert merged == {"db": {"port": "5432"}}


def test_parse_configured_fields_without_parsers_returns_input_mapping_without_copying() -> None:
    merged = {"db": {"port": 5432}}

    coerced = parse_configured_fields(merged, {"db.port": ()}, {})

    assert coerced is merged


def test_parse_configured_fields_with_raising_parser_raises_validation_error_with_provenance() -> None:
    with pytest.raises(ConfigValidationError) as exc_info:
        parse_configured_fields(
            {"db": {"port": "notanint"}},
            {"db.port": (ConfigField(parser=int),)},
            {"db.port": "primary"},
        )

    error = exc_info.value
    assert error.field_path == "db.port"
    assert error.sources == ("primary",)
    assert isinstance(error.original, ValueError)


@pytest.mark.parametrize(
    ("field_path", "secrets", "expected"),
    [
        pytest.param("db.password", frozenset(), False, id="no-secrets"),
        pytest.param("", frozenset({"db.password"}), True, id="root-error"),
        pytest.param("debug", frozenset({"db.password"}), True, id="top-level-error"),
        pytest.param("db.password", frozenset({"db.password"}), True, id="exact-secret"),
        pytest.param("db.password.inner", frozenset({"db.password"}), True, id="descendant-of-secret"),
        pytest.param("db.auth", frozenset({"db.auth.token"}), True, id="ancestor-of-secret"),
        pytest.param("db.host", frozenset({"db.password"}), True, id="sibling-in-same-mapping"),
        pytest.param("cache.host", frozenset({"db.password"}), False, id="unrelated-nested-branch"),
    ],
)
def test_error_may_expose_secret_with_axis(
    field_path: str,
    secrets: frozenset[str],
    expected: bool,
) -> None:
    assert error_may_expose_secret(field_path, secrets) is expected


class _UnfetchableSource:
    @property
    def name(self) -> str:
        return "bare:source"

    @property
    def profile(self) -> str | None:
        return None


def test_select_sync_sources_narrows_sync_and_binding_sources_in_order() -> None:
    memory = MemorySource({}, name="a")
    dual = DualSource()
    cli = ArgparseSource(argparse.Namespace(), parser=argparse.ArgumentParser())

    narrowed = select_sync_sources([memory, dual, cli], alternative="load_async()")

    assert narrowed == (memory, dual, cli)


def test_select_sync_sources_with_async_only_source_raises_naming_source_action_and_alternative() -> None:
    with pytest.raises(AsyncRequiredError) as exc_info:
        _ = select_sync_sources(
            [AsyncMemorySource(name="vault")],
            alternative="spec.load_async()",
            action="loaded",
        )

    message = str(exc_info.value)
    assert "vault" in message
    assert "loaded synchronously" in message
    assert "spec.load_async()" in message


def test_select_sync_sources_with_dual_source_returns_it() -> None:
    dual = DualSource(name="dual")

    assert select_sync_sources([dual], alternative="load_async()") == (dual,)


def test_select_sync_sources_with_unfetchable_source_raises_confiq_error() -> None:
    with pytest.raises(ConfiqError, match=r"bare:source.*neither fetch\(\) nor raw bindings"):
        _ = select_sync_sources([_UnfetchableSource()], alternative="load_async()")


def test_select_sync_sources_skips_profile_excluded_async_source_and_rejects_matching_profile() -> None:
    base = MemorySource({}, name="base")
    dev_async = AsyncMemorySource(name="dev-vault", profile="dev")

    assert select_sync_sources([base, dev_async], profile="prod", alternative="load_async()") == (base,)
    assert select_sync_sources([base, dev_async], profile=None, alternative="load_async()") == (base,)

    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*load_async\(\)"):
        _ = select_sync_sources([base, dev_async], profile="dev", alternative="load_async()")


def test_select_sync_sources_validates_all_source_entries_before_profile_filtering() -> None:
    with pytest.raises(TypeError, match="expected a Source in sources"):
        _ = select_sync_sources(
            [MemorySource({}, profile="dev"), "not-a-source"],  # pyright: ignore[reportArgumentType]  # exercising runtime guard
            profile="prod",
            alternative="load_async()",
        )


@pytest.mark.parametrize(
    "bad_sources",
    [
        pytest.param("config.toml", id="bare-str"),
        pytest.param(b"config.toml", id="bare-bytes"),
        pytest.param(MemorySource({}), id="bare-source"),
        pytest.param(["config.toml"], id="str-element"),
        pytest.param([{"port": 8080}], id="dict-element"),
    ],
)
def test_require_source_sequence_and_select_sync_sources_reject_invalid_inputs_with_type_error(
    bad_sources: object,
) -> None:
    with pytest.raises(TypeError):
        _ = require_source_sequence(bad_sources)
    with pytest.raises(TypeError):
        _ = select_sync_sources(bad_sources, alternative="load_async()")  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


class _MissingProfileSource:
    name: str = "custom"

    def fetch(self) -> dict[str, object]:
        return {}


class _MissingBothSource:
    pass


@pytest.mark.parametrize(
    ("bad_source", "expected_pattern"),
    [
        pytest.param(_MissingProfileSource(), r"missing required attribute\(s\): 'profile'", id="missing-profile"),
        pytest.param(_MissingBothSource(), r"missing required attribute\(s\): 'name', 'profile'", id="missing-both"),
    ],
)
def test_require_source_sequence_names_missing_source_protocol_attributes(
    bad_source: object,
    expected_pattern: str,
) -> None:
    with pytest.raises(TypeError, match=expected_pattern):
        _ = require_source_sequence([bad_source])


def test_parse_configured_fields_with_duplicate_config_fields_raises_schema_error() -> None:
    with pytest.raises(SchemaError, match="multiple ConfigField"):
        _ = parse_configured_fields(
            {"port": "8080"},
            {"port": (ConfigField(parser=int), ConfigField(parser=str))},
            {},
        )


class _BrokenSyncSource:
    def __init__(self, payload: Any) -> None:
        self._payload: Any = payload
        self.profile: str | None = None

    @property
    def name(self) -> str:
        return "broken:sync"

    def fetch(self) -> Any:
        return self._payload


class _BrokenAsyncSource:
    def __init__(self, payload: Any) -> None:
        self._payload: Any = payload
        self.profile: str | None = None

    @property
    def name(self) -> str:
        return "broken:async"

    async def fetch_async(self) -> Any:
        return self._payload


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(None, id="none"),
        pytest.param(["not", "a", "mapping"], id="list"),
        pytest.param({1: "bad-key"}, id="non-str-key"),
    ],
)
def test_resolve_rejects_broken_sync_and_async_source_payloads_with_source_error(payload: object) -> None:
    with pytest.raises(SourceError) as sync_exc:
        _ = resolve(SchemalessConfig, [_BrokenSyncSource(payload)])
    assert sync_exc.value.source_name == "broken:sync"

    with pytest.raises(SourceError) as async_exc:
        _ = asyncio.run(resolve_async(SchemalessConfig, [_BrokenAsyncSource(payload)]))
    assert async_exc.value.source_name == "broken:async"


def test__sources_for_ignores_empty_root_key_and_flat_dotted_keys() -> None:
    provenance = {"": "bad-source", "db.host": "flat-source", "databse.host": "file:app.toml"}
    segments = {
        "": ("",),
        "db.host": ("db.host",),
        "databse.host": ("databse", "host"),
    }

    assert _sources_for(provenance, "", loc_segments=(), segments=segments) == ()
    assert _sources_for(provenance, "db", loc_segments=("db",), segments=segments) == ()
    assert _sources_for(provenance, "db.host", loc_segments=("db", "host"), segments=segments) == ()
    assert _sources_for(provenance, "databse", loc_segments=("databse",), segments=segments) == ("file:app.toml",)
