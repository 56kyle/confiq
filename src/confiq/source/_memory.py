"""In-process configuration sources (immutable and thread-safe mutable)."""

from __future__ import annotations

import copy
import threading
from typing import TYPE_CHECKING
from typing import Any

from confiq._merge import FetchedEntry
from confiq._merge import merge_sources
from confiq._paths import validate_str_keyed_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping


class MemorySource:
    """Immutable in-process data source for defaults, overrides, and tests (design.md §5.4, §11.2)."""

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        name: str = "memory",
        profile: str | None = None,
    ) -> None:
        self._data: dict[str, Any] = copy.deepcopy(validate_str_keyed_mapping(data))
        self._name: str = name
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return self._name

    def fetch(self) -> Mapping[str, Any]:
        """Return a deep-copied snapshot so external mutation cannot corrupt the source."""
        return copy.deepcopy(self._data)


class MutableMemorySource:
    """Thread-safe mutable in-process source for dynamic overrides and live-reload tests (ADR 0059).

    Exposes replace() for full swaps, update() for deep-merged patches matching confiq's
    merge semantics, and clear() to reset to an empty mapping. Every read and write holds
    a lock and deep-copies so callers cannot alias internal state or observe partial updates.
    """

    def __init__(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        name: str = "memory",
        profile: str | None = None,
    ) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._data: dict[str, Any] = (
            copy.deepcopy(validate_str_keyed_mapping(data)) if data is not None else {}
        )
        self._name: str = name
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return self._name

    def fetch(self) -> Mapping[str, Any]:
        """Return a deep-copied snapshot of the current mapping."""
        with self._lock:
            return copy.deepcopy(self._data)

    def replace(self, data: Mapping[str, Any]) -> None:
        """Replace the stored mapping with a deep copy of *data*."""
        snapshot: dict[str, Any] = copy.deepcopy(validate_str_keyed_mapping(data))
        with self._lock:
            self._data = snapshot

    def update(self, data: Mapping[str, Any]) -> None:
        """Deep-merge *data* into the stored mapping using confiq merge semantics."""
        patch: dict[str, Any] = copy.deepcopy(validate_str_keyed_mapping(data))
        with self._lock:
            merged: Mapping[str, Any] = merge_sources(
                [
                    FetchedEntry(self._name, self._data),
                    FetchedEntry(self._name, patch),
                ],
            ).merged
            self._data = dict(merged)

    def clear(self) -> None:
        """Remove all stored keys, resetting the source to an empty mapping."""
        with self._lock:
            self._data = {}
