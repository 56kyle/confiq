"""Module containing merge logic for combining configuration sources."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any
from typing import cast


if TYPE_CHECKING:
    from collections.abc import Sequence

    from confiq._types import Provenance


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
    """Fold fetched sources low -> high into a single snapshot (ADR 0023, 0037, 0056).

    Later entries win on collision; provenance records the winning source per
    leaf (ADR 0003), and shadowed records lower-precedence sources overridden at
    each leaf in precedence order (ADR 0056).
    """
    state = _MergeState()
    for entry in fetched:
        state.apply(entry)
    return state.snapshot()


class _MergeState:
    """Accumulates merged config values alongside lockstep provenance and shadowed trails."""

    def __init__(self) -> None:
        self._merged: dict[str, Any] = {}
        self._provenance: dict[str, str] = {}
        self._shadowed: dict[str, list[str]] = {}

    def apply(self, entry: FetchedEntry) -> None:
        """Overlay one source's config-path mapping onto the accumulated state."""
        self._merge_mapping(self._merged, entry.data, source_name=entry.name, path_prefix="")

    def snapshot(self) -> ResolvedSnapshot:
        """Return a ResolvedSnapshot of the accumulated merge state."""
        frozen_shadowed = {path: tuple(trail) for path, trail in self._shadowed.items()}
        return ResolvedSnapshot(
            merged=self._merged,
            provenance=self._provenance,
            shadowed=frozen_shadowed,
        )

    def _merge_mapping(
        self,
        target: dict[str, object],
        overlay: Mapping[str, object],
        *,
        source_name: str,
        path_prefix: str,
    ) -> None:
        for key, incoming in overlay.items():
            path = f"{path_prefix}.{key}" if path_prefix else key
            if isinstance(incoming, Mapping):
                branch = self._ensure_branch(target, key, path)
                self._merge_mapping(
                    branch,
                    cast("Mapping[str, object]", incoming),
                    source_name=source_name,
                    path_prefix=path,
                )
            else:
                self._record_leaf(target, key, path, incoming, source_name)

    def _ensure_branch(self, target: dict[str, object], key: str, path: str) -> dict[str, object]:
        existing = target.get(key)
        if isinstance(existing, dict):
            return cast("dict[str, object]", existing)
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
        previous = self._provenance.get(path)
        if previous is not None:
            self._shadowed.setdefault(path, []).append(previous)
        target[key] = value
        self._provenance[path] = source_name
        self._purge_descendants(path)

    def _purge_descendants(self, path: str) -> None:
        """Drop stale provenance and shadowed entries for a subtree replaced by a leaf (ADR 0037, 0056)."""
        prefix = f"{path}."
        for mapping in (self._provenance, self._shadowed):
            stale_keys = [key for key in mapping if key.startswith(prefix)]
            for key in stale_keys:
                del mapping[key]
