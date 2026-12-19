"""Read-only mapping wrapper for schemaless configuration."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from collections.abc import Mapping
from typing import Any
from typing import cast

from typing_extensions import Self
from typing_extensions import override


class SchemalessConfig(Mapping[str, Any]):
    """Read-only mapping that deep-copies on construction and wraps nested mappings recursively (design.md §7.4)."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        self._data: Mapping[str, object] = copy.deepcopy(dict(data))

    @classmethod
    def _from_owned(cls, data: Mapping[str, object]) -> Self:
        """Construct a read-only view over an already-owned nested mapping without re-copying."""
        instance: Self = cls.__new__(cls)
        instance._data = data
        return instance

    @override
    def __getitem__(self, key: str) -> Any:  # pyright: ignore[reportAny]  # §7.4 opt-out: subscript is untyped by design
        """Return the value for *key*, wrapping nested mappings in SchemalessConfig."""
        value: object = self._data[key]
        if isinstance(value, Mapping):
            return self._from_owned(cast("Mapping[str, object]", value))
        return value

    @override
    def __iter__(self) -> Iterator[str]:
        """Iterate over top-level configuration keys."""
        return iter(self._data)

    @override
    def __len__(self) -> int:
        """Return the number of top-level configuration keys."""
        return len(self._data)

    @override
    def __repr__(self) -> str:
        """Return a developer-readable representation of the mapping."""
        return f"{type(self).__name__}({dict(self._data)!r})"
