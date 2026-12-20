"""Unit tests pinning the in-process sources (`confiq.source._memory`)."""

from __future__ import annotations

import threading
from typing import Any

import pytest

from confiq import MemorySource
from confiq import MutableMemorySource


def test_memory_source_fetch_returns_the_data() -> None:
    source = MemorySource({"host": "localhost", "db": {"port": 5432}})

    assert source.fetch() == {"host": "localhost", "db": {"port": 5432}}


def test_memory_source_fetch_returns_snapshot_isolated_from_returned_mutation() -> None:
    source = MemorySource({"db": {"port": 5432}})

    snapshot = source.fetch()
    snapshot["db"]["port"] = 9999

    assert source.fetch() == {"db": {"port": 5432}}


def test_memory_source_fetch_isolated_from_top_level_mutation_of_original() -> None:
    original = {"host": "localhost"}
    source = MemorySource(original)

    original["host"] = "changed"

    assert source.fetch() == {"host": "localhost"}


def test_memory_source_fetch_isolated_from_nested_mutation_of_original() -> None:
    original = {"db": {"port": 5432}}
    source = MemorySource(original)

    original["db"]["port"] = 9999

    assert source.fetch() == {"db": {"port": 5432}}


def test_memory_source_exposes_default_name_and_profile() -> None:
    source = MemorySource({})

    assert source.name == "memory"
    assert source.profile is None


def test_memory_source_exposes_custom_name_and_profile() -> None:
    source = MemorySource({}, name="fixtures", profile="test")

    assert source.name == "fixtures"
    assert source.profile == "test"


def test_mutable_memory_source_defaults_to_empty_mapping() -> None:
    source = MutableMemorySource()

    assert source.fetch() == {}
    assert source.name == "memory"
    assert source.profile is None


def test_mutable_memory_source_exposes_custom_name_and_profile() -> None:
    source = MutableMemorySource({}, name="runtime", profile="dev")

    assert source.name == "runtime"
    assert source.profile == "dev"


def test_mutable_memory_source_isolates_initial_input_from_caller_mutation() -> None:
    initial: dict[str, Any] = {"db": {"host": "db-1", "port": 5432}}
    source = MutableMemorySource(initial)

    initial["db"]["host"] = "mutated-input"

    assert source.fetch() == {"db": {"host": "db-1", "port": 5432}}


def test_mutable_memory_source_isolates_fetched_snapshot_from_mutation() -> None:
    source = MutableMemorySource({"db": {"host": "db-1", "port": 5432}})

    snapshot = source.fetch()
    snapshot["db"]["port"] = 9999

    assert source.fetch() == {"db": {"host": "db-1", "port": 5432}}


def test_mutable_memory_source_replace_swaps_entire_mapping_and_isolates_input() -> None:
    source = MutableMemorySource({"db": {"host": "db-1", "port": 5432}, "debug": True})
    replacement: dict[str, Any] = {"db": {"host": "db-2"}}

    source.replace(replacement)
    replacement["db"]["host"] = "mutated-after-replace"

    assert source.fetch() == {"db": {"host": "db-2"}}


def test_mutable_memory_source_update_deep_merges_and_replaces_lists() -> None:
    source = MutableMemorySource({"db": {"host": "db-1", "port": 5432}, "tags": ["a", "b"], "debug": False})
    tags = ["c"]
    patch: dict[str, Any] = {"db": {"host": "db-2"}, "tags": tags}

    source.update(patch)
    patch["db"]["host"] = "mutated-after-update"
    tags.append("leaked")

    assert source.fetch() == {"db": {"host": "db-2", "port": 5432}, "tags": ["c"], "debug": False}


def test_mutable_memory_source_update_replaces_scalar_and_mapping_shapes() -> None:
    source = MutableMemorySource({"endpoint": "http://simple", "nested": {"a": 1}})

    source.update({"endpoint": {"host": "db", "port": 5432}, "nested": "flattened"})

    assert source.fetch() == {"endpoint": {"host": "db", "port": 5432}, "nested": "flattened"}


def test_mutable_memory_source_clear_resets_to_empty_mapping() -> None:
    source = MutableMemorySource({"host": "localhost"})

    source.clear()

    assert source.fetch() == {}


def test_mutable_memory_source_concurrent_mutations_and_fetches_yield_consistent_snapshots() -> None:
    source = MutableMemorySource({"db": {"host": "host-0", "port": 5400}})
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def writer() -> None:
        try:
            barrier.wait(timeout=5)
            for step in range(1, 100):
                if step % 3 == 0:
                    source.clear()
                    source.replace({"db": {"host": f"host-{step}", "port": 5400 + step}})
                elif step % 2 == 0:
                    source.update({"db": {"host": f"host-{step}", "port": 5400 + step}})
                else:
                    source.replace({"db": {"host": f"host-{step}", "port": 5400 + step}})
        except BaseException as error:  # noqa: BLE001  # capture worker thread errors for main-thread assertion
            errors.append(error)

    def reader() -> None:
        try:
            barrier.wait(timeout=5)
            for _ in range(100):
                snapshot = source.fetch()
                if not snapshot:
                    continue
                db = snapshot.get("db")
                assert isinstance(db, dict)
                host = db.get("host")
                port = db.get("port")
                assert isinstance(host, str)
                assert isinstance(port, int)
                step = int(host.removeprefix("host-"))
                assert port == 5400 + step
        except BaseException as error:  # noqa: BLE001  # capture worker thread errors for main-thread assertion
            errors.append(error)

    writer_thread = threading.Thread(target=writer)
    reader_thread = threading.Thread(target=reader)
    writer_thread.start()
    reader_thread.start()
    writer_thread.join(timeout=10)
    reader_thread.join(timeout=10)

    assert not writer_thread.is_alive()
    assert not reader_thread.is_alive()
    assert errors == []


def test_memory_sources_reject_non_str_keys() -> None:
    bad_data: Any = {1: "bad"}
    with pytest.raises(ValueError, match="mapping keys must be str"):
        _ = MemorySource(bad_data)
    with pytest.raises(ValueError, match="mapping keys must be str"):
        _ = MutableMemorySource(bad_data)
    source = MutableMemorySource()
    with pytest.raises(ValueError, match="mapping keys must be str"):
        source.replace(bad_data)
    with pytest.raises(ValueError, match="mapping keys must be str"):
        source.update(bad_data)
