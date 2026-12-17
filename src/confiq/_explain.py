"""Module defining resolution explanation types and formatting (ADR 0056)."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar
from typing import cast

from pydantic import BaseModel
from typing_extensions import override

from confiq.adapter._path_table import is_secret_value
from confiq.adapter._path_table import leaf_paths


if TYPE_CHECKING:
    from collections.abc import Sequence

    from confiq._merge import ResolvedSnapshot
    from confiq._types import FieldAnnotations


_T_co = TypeVar("_T_co", covariant=True)

SECRET_MASK = "**********"  # noqa: S105  # redaction placeholder, not a credential
_DEFAULT_SOURCE_LABEL = "<default>"


@dataclass(frozen=True)
class FieldOrigin:
    """Provenance record for a single resolved configuration leaf (ADR 0056)."""

    path: str
    value: object
    source: str | None
    shadowed: tuple[str, ...] = ()
    is_secret: bool = False


@dataclass(frozen=True)
class Explanation(Generic[_T_co]):
    """Validated configuration paired with its per-leaf provenance explanation (ADR 0056)."""

    value: _T_co
    entries: tuple[FieldOrigin, ...]

    @override
    def __str__(self) -> str:
        """Render each leaf on one line with its value, winning source (or default), and shadowed trail."""
        return "\n".join(_format_entry(entry) for entry in self.entries)


def build_explanation(
    schema: type[Any] | None,
    value: _T_co,
    metadata: FieldAnnotations,
    snapshot: ResolvedSnapshot,
    secrets: frozenset[str],
) -> Explanation[_T_co]:
    """Project a resolved value and retained snapshot into an Explanation (ADR 0043, 0055, 0056).

    For typed schemas, includes every leaf present on the validated value (including schema
    defaults as source=None and allowed extras) and masks Pydantic Secret* fields. Parent
    paths of dict or Optional-model fields that have deeper provenance entries are suppressed
    so they are not misattributed as <default>, while secret mapping leaves stay collapsed
    and masked as a single entry. For schemaless resolution, projects every leaf in the
    merged snapshot.
    """
    if schema is None:
        entries = tuple(
            _schemaless_entry(path, snapshot) for path in sorted(snapshot.provenance)
        )
        return Explanation(value=value, entries=entries)

    provenance_keys = set(snapshot.provenance)
    candidate_paths = _resolved_candidate_paths(leaf_paths(metadata), provenance_keys, secrets)
    resolved_entries: list[FieldOrigin] = []
    for path in candidate_paths:
        present, resolved = _read_resolved_path(value, path.split("."))
        if not present:
            continue
        is_secret = path in secrets or is_secret_value(resolved)
        display_value: object = _mask_if_secret(resolved, is_secret=is_secret)
        source, shadowed = _resolve_leaf_origin(path, snapshot, is_secret=is_secret)
        resolved_entries.append(
            FieldOrigin(
                path=path,
                value=display_value,
                source=source,
                shadowed=shadowed,
                is_secret=is_secret,
            ),
        )
    return Explanation(value=value, entries=tuple(resolved_entries))


def _resolved_candidate_paths(
    schema_leaves: frozenset[str],
    provenance_keys: set[str],
    secrets: frozenset[str],
) -> list[str]:
    """Compute sorted leaf paths without parent/child duplication or secret-subtree expansion."""
    candidates: set[str] = set()
    for path in schema_leaves | provenance_keys:
        if any(path.startswith(f"{secret}.") for secret in secrets):
            continue
        if path not in secrets and any(other.startswith(f"{path}.") for other in provenance_keys):
            continue
        candidates.add(path)
    return sorted(candidates)


def _resolve_leaf_origin(
    path: str,
    snapshot: ResolvedSnapshot,
    *,
    is_secret: bool,
) -> tuple[str | None, tuple[str, ...]]:
    """Resolve winning source and shadowed trail for *path*, aggregating secret mapping subtrees."""
    direct = snapshot.provenance.get(path)
    if direct is not None or not is_secret:
        return direct, snapshot.shadowed.get(path, ())
    prefix = f"{path}."
    child_sources = [source for key, source in snapshot.provenance.items() if key.startswith(prefix)]
    if not child_sources:
        return None, ()
    return child_sources[-1], ()


def _schemaless_entry(path: str, snapshot: ResolvedSnapshot) -> FieldOrigin:
    _present, merged_value = _read_resolved_path(snapshot.merged, path.split("."))
    return FieldOrigin(
        path=path,
        value=merged_value,
        source=snapshot.provenance[path],
        shadowed=snapshot.shadowed.get(path, ()),
        is_secret=False,
    )


def _read_resolved_path(root: object, segments: Sequence[str]) -> tuple[bool, object]:
    """Read a dotted path across declared model/dataclass fields, mappings, or instance attributes.

    Restricts lookup on BaseModel and dataclass instances to declared fields (plus BaseModel
    model_extra) so dropped unknown keys sharing a method name such as 'model_dump' or 'copy'
    never resolve to bound methods.
    """
    current: object = root
    for segment in segments:
        found, current = _read_segment(current, segment)
        if not found:
            return False, None
    return True, current


def _read_segment(current: object, segment: str) -> tuple[bool, object]:
    if isinstance(current, Mapping):
        mapping = cast("Mapping[str, object]", current)
        if segment not in mapping:
            return False, None
        return True, mapping[segment]
    if isinstance(current, BaseModel):
        if segment in type(current).model_fields:
            return True, cast("object", getattr(current, segment))
        extras = current.model_extra
        if extras is not None and segment in extras:
            return True, cast("object", extras[segment])
        return False, None
    if dataclasses.is_dataclass(current) and not isinstance(current, type):
        field_names = {dataclass_field.name for dataclass_field in dataclasses.fields(current)}
        if segment in field_names:
            return True, cast("object", getattr(current, segment))
        return False, None
    instance_attributes = getattr(current, "__dict__", None)
    if isinstance(instance_attributes, dict) and segment in instance_attributes:
        return True, cast("object", instance_attributes[segment])
    return False, None


def _mask_if_secret(value: object, *, is_secret: bool) -> object:
    if not is_secret:
        return value
    return None if value is None else SECRET_MASK


def _format_entry(entry: FieldOrigin) -> str:
    origin = _DEFAULT_SOURCE_LABEL if entry.source is None else f"from {entry.source}"
    if entry.shadowed:
        overridden = ", ".join(entry.shadowed)
        origin = f"{origin}, overriding {overridden}"
    return f"{entry.path} = {entry.value!r}  ({origin})"
