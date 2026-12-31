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
    """Merged mapping paired with per-leaf provenance, shadowed trails, and exact key segments (ADR 0037, 0056)."""

    merged: Mapping[str, Any]
    provenance: Provenance
    shadowed: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    segments: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])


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
    """Mutable accumulator keeping merged values, provenance, shadowed trails, and key segments in lockstep."""

    def __init__(self) -> None:
        self._merged: dict[str, Any] = {}
        self._provenance: dict[str, str] = {}
        self._shadowed: dict[str, list[str]] = {}
        self._segments: dict[str, tuple[str, ...]] = {}

    def apply(self, entry: FetchedEntry) -> None:
        """Overlay one source's config-path mapping onto the accumulated state."""
        self._merge_mapping(self._merged, entry.data, source_name=entry.name, path_segments=())

    def snapshot(self) -> ResolvedSnapshot:
        """Return a ResolvedSnapshot capturing the accumulated merge state."""
        frozen_shadowed: dict[str, tuple[str, ...]] = {
            path: tuple(trail) for path, trail in self._shadowed.items()
        }
        return ResolvedSnapshot(
            merged=self._merged,
            provenance=self._provenance,
            shadowed=frozen_shadowed,
            segments=self._segments,
        )

    def _merge_mapping(
        self,
        target: dict[str, object],
        overlay: Mapping[_KT, object],
        *,
        source_name: str,
        path_segments: tuple[str, ...],
    ) -> None:
        """Recursively overlay *overlay* onto *target*, tracking provenance at each leaf."""
        path_prefix: str = ".".join(path_segments)
        for key, incoming in overlay.items():
            if not isinstance(key, str):
                location: str = f" at {path_prefix!r}" if path_prefix else ""
                raise ValueError(f"mapping keys must be str{location}, got {type(key).__name__} ({key!r})")
            next_segments: tuple[str, ...] = (*path_segments, key)
            path: str = ".".join(next_segments)
            if is_object_mapping(incoming):
                branch: dict[str, object] = self._ensure_branch(target, key, path)
                self._merge_mapping(
                    branch,
                    incoming,
                    source_name=source_name,
                    path_segments=next_segments,
                )
            else:
                self._record_leaf(target, key, path, next_segments, incoming, source_name)

    def _ensure_branch(self, target: dict[str, object], key: str, path: str) -> dict[str, object]:
        """Return an existing nested dict at *key*, or replace a scalar leaf with a fresh branch."""
        existing: object = target.get(key)
        if is_str_dict(existing):
            return existing
        had_scalar: bool = key in target
        branch: dict[str, object] = {}
        target[key] = branch
        if had_scalar:
            _ = self._provenance.pop(path, None)
            _ = self._shadowed.pop(path, None)
            _ = self._segments.pop(path, None)
        return branch

    def _record_leaf(
        self,
        target: dict[str, object],
        key: str,
        path: str,
        path_segments: tuple[str, ...],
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
        self._segments[path] = path_segments
        self._purge_descendants(path_segments)

    def _purge_descendants(self, path_segments: tuple[str, ...]) -> None:
        """Drop stale provenance, shadowed, and segment entries beneath a subtree replaced by a leaf (ADR 0037, 0056)."""
        depth: int = len(path_segments)
        stale_keys: list[str] = [
            key
            for key, entry_segments in self._segments.items()
            if len(entry_segments) > depth and entry_segments[:depth] == path_segments
        ]
        for key in stale_keys:
            _ = self._provenance.pop(key, None)
            _ = self._shadowed.pop(key, None)
            _ = self._segments.pop(key, None)
