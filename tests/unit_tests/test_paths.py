"""Unit tests pinning dotted-path mapping helpers (`confiq._paths`)."""

from __future__ import annotations

from typing import Any

import pytest

from confiq._paths import _EMPTY_SEGMENTS_MESSAGE
from confiq._paths import LookupHit
from confiq._paths import ancestor_paths
from confiq._paths import insert_mapping_path
from confiq._paths import read_mapping_path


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
