"""Module defining an in-process configuration source for testing."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING
from typing import Any


if TYPE_CHECKING:
    from collections.abc import Mapping


class MemorySource:
    """In-process data source: the testing workhorse and the splice used by spec_with (design.md §5.4, §11.2)."""

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        name: str = "memory",
        profile: str | None = None,
    ) -> None:
        self._data: dict[str, Any] = copy.deepcopy(dict(data))
        self._name: str = name
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        return self._name

    def fetch(self) -> Mapping[str, Any]:
        """Return a deep-copied snapshot so neither caller nor input can corrupt the source."""
        return copy.deepcopy(self._data)
