"""Unit tests pinning dotted-path mapping helpers (`confiq._paths`)."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from confiq._paths import _EMPTY_SEGMENTS_MESSAGE
from confiq._paths import LookupHit
from confiq._paths import ancestor_paths
from confiq._paths import expand_dotted_overrides
from confiq._paths import insert_mapping_path
from confiq._paths import read_mapping_path
from confiq._paths import validate_str_keyed_mapping


@pytest.mark.parametrize(
    ("data", "segments", "expected"),
    [
        pytest.param({"a": {"b": 1}}, ("a", "b"), LookupHit(1), id="nested-value"),
        pytest.param({"a": {"b": None}}, ("a", "b"), LookupHit(None), id="present-none-value"),
        pytest.param({"a": {"b": 1}}, ("a", "missing"), None, id="missing-leaf"),
        pytest.param({"a": "scalar"}, ("a", "b"), None, id="non-mapping-intermediate"),
        pytest.param({"a": 1}, (), None, id="empty-segments"),
    ],
)
def test_read_mapping_path_with_axis(
    data: dict[str, Any],
    segments: tuple[str, ...],
    expected: LookupHit | None,
) -> None:
    assert read_mapping_path(data, segments) == expected


def test_insert_mapping_path_writes_top_level_key() -> None:
    root: dict[str, Any] = {}

    insert_mapping_path(root, ("debug",), True)

    assert root == {"debug": True}


def test_insert_mapping_path_overwrites_existing_leaf_value() -> None:
    root: dict[str, Any] = {"db": {"port": 5432}}

    insert_mapping_path(root, ("db", "port"), 6432)

    assert root == {"db": {"port": 6432}}


def test_insert_mapping_path_creates_nested_dicts_and_preserves_siblings() -> None:
    root: dict[str, Any] = {"db": {"host": "localhost"}}

    insert_mapping_path(root, ("db", "port"), 5432)

    assert root == {"db": {"host": "localhost", "port": 5432}}


def test_insert_mapping_path_replaces_non_dict_intermediate() -> None:
    root: dict[str, Any] = {"db": "scalar"}

    insert_mapping_path(root, ("db", "host"), "localhost")

    assert root == {"db": {"host": "localhost"}}


def test_insert_mapping_path_with_empty_segments_raises_value_error() -> None:
    root: dict[str, Any] = {}

    with pytest.raises(ValueError, match=_EMPTY_SEGMENTS_MESSAGE):
        insert_mapping_path(root, (), "value")


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        pytest.param((), frozenset(), id="empty"),
        pytest.param(("debug", "port"), frozenset(), id="top-level-only"),
        pytest.param(("a.b.c", "a.d"), frozenset({"a", "a.b"}), id="multi-depth"),
    ],
)
def test_ancestor_paths_with_axis(paths: tuple[str, ...], expected: frozenset[str]) -> None:
    assert ancestor_paths(paths) == expected


def test_validate_str_keyed_mapping_accepts_nested_str_mappings_and_preserves_list_elements() -> None:
    validated = validate_str_keyed_mapping({"db": {"host": "localhost"}, "items": [{1: "a"}]})

    assert validated == {"db": {"host": "localhost"}, "items": [{1: "a"}]}


@pytest.mark.parametrize(
    "bad_input",
    [
        pytest.param(None, id="none"),
        pytest.param(["a"], id="list"),
        pytest.param({1: "hello"}, id="top-level-int-key"),
        pytest.param({True: "hello"}, id="top-level-bool-key"),
        pytest.param({"db": {1: "hello"}}, id="nested-int-key"),
    ],
)
def test_validate_str_keyed_mapping_rejects_non_mappings_and_non_str_keys(bad_input: object) -> None:
    with pytest.raises(ValueError, match="mapping"):
        _ = validate_str_keyed_mapping(bad_input)


def test_expand_dotted_overrides_passes_nested_dicts_through_and_preserves_nested_dotted_keys() -> None:
    raw: dict[str, Any] = {
        "database": {"host": "db.internal", "port": 5432},
        "labels": {"app.kubernetes.io/name": "api"},
    }

    expanded = expand_dotted_overrides(raw)

    assert expanded == {
        "database": {"host": "db.internal", "port": 5432},
        "labels": {"app.kubernetes.io/name": "api"},
    }
    assert expanded is not raw
    assert expanded["database"] is not raw["database"]


def test_expand_dotted_overrides_expands_top_level_dotted_keys_only() -> None:
    expanded = expand_dotted_overrides(
        {
            "database.host": "override-host",
            "a.b.c": 1,
            "k8s.labels": {"app.kubernetes.io/name": "api"},
        },
    )

    assert expanded == {
        "database": {"host": "override-host"},
        "a": {"b": {"c": 1}},
        "k8s": {"labels": {"app.kubernetes.io/name": "api"}},
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(
            {"database": {"port": 5432}, "database.host": "override-host"},
            {"database": {"port": 5432, "host": "override-host"}},
            id="nested-then-dotted",
        ),
        pytest.param(
            {"database.host": "override-host", "database": {"port": 5432}},
            {"database": {"host": "override-host", "port": 5432}},
            id="dotted-then-nested",
        ),
        pytest.param(
            {"a": {"b": {"x": 1}}, "a.b": {"y": 2}},
            {"a": {"b": {"x": 1, "y": 2}}},
            id="deep-nested-merge",
        ),
        pytest.param(
            {"a": {"b": {"c": {"x": 1}}}, "a.b": {"c": {"y": 2}}},
            {"a": {"b": {"c": {"x": 1, "y": 2}}}},
            id="recursive-nested-dict-merge",
        ),
    ],
)
def test_expand_dotted_overrides_merges_non_conflicting_nested_and_dotted_entries(
    raw: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    assert expand_dotted_overrides(raw) == expected


def test_expand_dotted_overrides_accepts_read_only_mapping_proxy() -> None:
    proxy: MappingProxyType[str, Any] = MappingProxyType({"db.host": "readonly"})

    assert expand_dotted_overrides(proxy) == {"db": {"host": "readonly"}}


@pytest.mark.parametrize(
    ("bad_input", "match"),
    [
        pytest.param({"": "value"}, "must not be empty", id="empty-key"),
        pytest.param({".host": "value"}, "empty path segment", id="leading-dot"),
        pytest.param({"host.": "value"}, "empty path segment", id="trailing-dot"),
        pytest.param({"db..host": "value"}, "empty path segment", id="consecutive-dots"),
        pytest.param({1: "value"}, "mapping keys must be str", id="non-str-key"),
        pytest.param(
            {"db": {"host": "a"}, "db.host": "b"},
            "conflicting override entries.*'db.host'",
            id="leaf-conflict-nested-first",
        ),
        pytest.param(
            {"db.host": "b", "db": {"host": "a"}},
            "conflicting override entries.*'db.host'",
            id="leaf-conflict-dotted-first",
        ),
        pytest.param({"db": "scalar", "db.host": "b"}, "conflicting override entries.*'db'", id="scalar-then-dotted"),
        pytest.param({"db.host": "b", "db": "scalar"}, "conflicting override entries.*'db'", id="dotted-then-scalar"),
        pytest.param(
            {"db": {"host": "a"}, "db.host.sub": "b"},
            "conflicting override entries.*'db.host'",
            id="nested-scalar-then-deeper-dotted",
        ),
        pytest.param(
            {"db.host.sub": "b", "db": {"host": "a"}},
            "conflicting override entries.*'db.host'",
            id="deeper-dotted-then-nested-scalar",
        ),
        pytest.param(
            {"a": {"b": {"x": 1}}, "a.b": {"x": 2}}, "conflicting override entries.*'a.b.x'", id="deep-leaf-conflict"
        ),
    ],
)
def test_expand_dotted_overrides_rejects_malformed_and_conflicting_inputs(
    bad_input: dict[Any, Any],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        _ = expand_dotted_overrides(bad_input)
