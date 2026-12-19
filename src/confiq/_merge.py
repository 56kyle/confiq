"""Deep-merge logic combining ordered configuration sources with provenance tracking."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

from confiq._paths import is_object_mapping
from confiq._paths import is_str_dict


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq._types import Provenance


_KT = TypeVar("_KT")


@dataclass(frozen=True)
class FetchedEntry:
    """Config-path-shaped data contributed by one source at the bind-to-merge boundary (ADR 0023)."""

    name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class ResolvedSnapshot:
    """Merged mapping paired with per-leaf winning provenance and shadowed override trails (ADR 0037, 0056)."""

    merged: Mapping[str, Any]
    provenance: Provenance
    shadowed: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])


def merge_sources(fetched: Sequence[FetchedEntry]) -> ResolvedSnapshot:
    """Fold *fetched* sources from lowest to highest precedence into a ResolvedSnapshot (ADR 0037, 0056).

    Later entries win on key collision. Provenance records the winning source per leaf, and
    shadowed records lower-precedence sources overridden at each leaf in precedence order.
    """
    state: _MergeState = _MergeState()
    for entry in fetched:
        state.apply(entry)
    return state.snapshot()


class _MergeState:
    """Mutable accumulator keeping merged values, provenance, and shadowed trails in lockstep."""

    def __init__(self) -> None:
        self._merged: dict[str, Any] = {}
        self._provenance: dict[str, str] = {}
        self._shadowed: dict[str, list[str]] = {}

    def apply(self, entry: FetchedEntry) -> None:
        """Overlay one source's config-path mapping onto the accumulated state."""
        self._merge_mapping(self._merged, entry.data, source_name=entry.name, path_prefix="")

    def snapshot(self) -> ResolvedSnapshot:
        """Return a ResolvedSnapshot capturing the accumulated merge state."""
        frozen_shadowed: dict[str, tuple[str, ...]] = {
            path: tuple(trail) for path, trail in self._shadowed.items()
        }
        return ResolvedSnapshot(
            merged=self._merged,
            provenance=self._provenance,
            shadowed=frozen_shadowed,
        )

    def _merge_mapping(
        self,
        target: dict[str, object],
        overlay: Mapping[_KT, object],
        *,
        source_name: str,
        path_prefix: str,
    ) -> None:
        """Recursively overlay *overlay* onto *target*, tracking provenance at each leaf."""
        for key, incoming in overlay.items():
            if not isinstance(key, str):
                location: str = f" at {path_prefix!r}" if path_prefix else ""
                raise ValueError(f"mapping keys must be str{location}, got {type(key).__name__} ({key!r})")
            path: str = f"{path_prefix}.{key}" if path_prefix else key
            if is_object_mapping(incoming):
                branch: dict[str, object] = self._ensure_branch(target, key, path)
                self._merge_mapping(
                    branch,
                    incoming,
                    source_name=source_name,
                    path_prefix=path,
                )
            else:
                self._record_leaf(target, key, path, incoming, source_name)

    def _ensure_branch(self, target: dict[str, object], key: str, path: str) -> dict[str, object]:
        """Return an existing nested dict at *key*, or replace a scalar leaf with a fresh branch."""
        existing: object = target.get(key)
        if is_str_dict(existing):
            return existing
        branch: dict[str, object] = {}
        target[key] = branch
        _ = self._provenance.pop(path, None)
        _ = self._shadowed.pop(path, None)
        return branch

    def _record_leaf(
        self,
        target: dict[str, object],
        key: str,
        path: str,
        value: object,
        source_name: str,
    ) -> None:
        """Write a leaf value, update provenance and shadowed history, and drop stale descendants."""
        previous: str | None = self._provenance.get(path)
        if previous is not None:
            self._shadowed.setdefault(path, []).append(previous)
            del self._provenance[path]
        target[key] = value
        self._provenance[path] = source_name
        self._purge_descendants(path)

    def _purge_descendants(self, path: str) -> None:
        """Drop stale provenance and shadowed entries beneath a subtree replaced by a leaf (ADR 0037, 0056)."""
        prefix: str = f"{path}."
        for mapping in (self._provenance, self._shadowed):
            stale_keys: list[str] = [key for key in mapping if key.startswith(prefix)]
            for key in stale_keys:
                del mapping[key]
