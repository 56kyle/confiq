"""Module containing merge logic for combining configuration sources."""

from __future__ import annotations

from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import cast

from confiq._types import Provenance


@dataclass(frozen=True)
class FetchedEntry:
    name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class ResolvedSnapshot:
    merged: Mapping[str, Any]
    provenance: Provenance
    shadowed: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def merge_sources(fetched: Sequence[FetchedEntry]) -> ResolvedSnapshot:
    """Fold fetched sources low → high into a single snapshot (ADR 0023, 0037, 0056).

    Later entries win on collision; provenance records the winning source per
    leaf (ADR 0003), and shadowed records lower-precedence sources overridden at
    each leaf in precedence order (ADR 0056).
    """
    merged: dict[str, Any] = {}
    provenance: dict[str, str] = {}
    shadowed: dict[str, list[str]] = {}
    for entry in fetched:
        _deep_merge(merged, entry.data, entry.name, provenance, shadowed, "")
    frozen_shadowed = {path: tuple(trail) for path, trail in shadowed.items()}
    return ResolvedSnapshot(merged=merged, provenance=provenance, shadowed=frozen_shadowed)


def _deep_merge(
    base: dict[str, object],
    overlay: Mapping[str, object],
    source_name: str,
    provenance: dict[str, str],
    shadowed: dict[str, list[str]],
    path_prefix: str,
) -> None:
    """Recursively merge overlay into base, co-producing provenance and override trail (ADR 0037, 0056).

    Uniform overwrite: type conflicts replace wholesale and never raise;
    validation downstream is the refusal locus. Lists replace wholesale with no
    per-element paths (ADR 0026). None overwrites.
    """
    for key, incoming in overlay.items():
        path = f"{path_prefix}.{key}" if path_prefix else key
        current = base.get(key)
        if isinstance(incoming, Mapping):
            if isinstance(current, dict):
                target = cast("dict[str, object]", current)
            else:
                target = {}
                base[key] = target
                _ = provenance.pop(path, None)
                _ = shadowed.pop(path, None)
            _deep_merge(
                target,
                cast("Mapping[str, object]", incoming),
                source_name,
                provenance,
                shadowed,
                path,
            )
        else:
            previous = provenance.get(path)
            if previous is not None:
                shadowed.setdefault(path, []).append(previous)
            base[key] = incoming
            provenance[path] = source_name
            _purge_descendants(provenance, shadowed, path)


def _purge_descendants(
    provenance: dict[str, str],
    shadowed: dict[str, list[str]],
    path: str,
) -> None:
    """Drop stale provenance and shadowed entries for a subtree replaced by a leaf (ADR 0037, 0056)."""
    prefix = f"{path}."
    stale_provenance = [key for key in provenance if key.startswith(prefix)]
    for key in stale_provenance:
        del provenance[key]
    stale_shadowed = [key for key in shadowed if key.startswith(prefix)]
    for key in stale_shadowed:
        del shadowed[key]
