"""Resolution explanation types, leaf projection, and formatting (ADR 0056)."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from dataclasses import field
from typing import Mapping
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar
from typing import cast
from typing import overload

from pydantic import BaseModel
from typing_extensions import override

from confiq._paths import LookupHit
from confiq._paths import is_object_dict
from confiq._paths import is_object_mapping
from confiq._paths import read_mapping_path
from confiq._schemaless import SchemalessConfig
from confiq.adapter._path_table import is_secret_value
from confiq.adapter._path_table import leaf_paths


if TYPE_CHECKING:
    from _typeshed import DataclassInstance
    from collections.abc import Iterable
    from collections.abc import Sequence

    from confiq._merge import ResolvedSnapshot
    from confiq._types import FieldAnnotations


_T_co = TypeVar("_T_co", covariant=True)
_DefaultT = TypeVar("_DefaultT")

SECRET_MASK: str = "**********"  # noqa: S105  # redaction placeholder, not a credential
_DEFAULT_SOURCE_LABEL: str = "<default>"
_MISSING: object = object()


@dataclass(frozen=True)
class FieldOrigin:
    """Provenance record for a single resolved configuration leaf (ADR 0056).

    Attributes:
        path: Dotted field path (e.g. ``"database.host"``).
        value: Resolved value for this leaf, already masked with ``"**********"`` when
            ``is_secret`` is True and the value is not None.
        source: Name of the winning source, or None when the schema's default value won.
        shadowed: Tuple of lower-precedence source names overridden at this path, in
            lowest-to-highest precedence order. Stores source names only, never raw
            shadowed values.
        is_secret: True when the field uses a Pydantic ``SecretStr``, ``SecretBytes``,
            or ``Secret[T]`` type.
    """

    path: str
    value: object
    source: str | None
    shadowed: tuple[str, ...] = ()
    is_secret: bool = False


@dataclass(frozen=True)
class Explanation(Generic[_T_co]):
    """Validated configuration paired with its per-leaf provenance explanation (ADR 0056, 0065).

    Supports keyed lookup by exact ``FieldOrigin.path`` (``report["database.host"]``,
    ``report.get("database.host")``, ``"database.host" in report``), including paths
    containing literal dots inside mapping fields (for example,
    ``report["labels.app.kubernetes.io/env"]``).

    Attributes:
        value: Validated configuration object of type ``T``.
        entries: Sorted tuple of ``FieldOrigin`` records, one per resolved leaf.
    """

    value: _T_co
    entries: tuple[FieldOrigin, ...]
    _index: dict[str, FieldOrigin] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index entries by exact path string, rejecting duplicate paths."""
        index: dict[str, FieldOrigin] = {}
        for entry in self.entries:
            if entry.path in index:
                raise ValueError(f"duplicate explanation entry path: {entry.path!r}")
            index[entry.path] = entry
        object.__setattr__(self, "_index", index)

    def __getitem__(self, path: str) -> FieldOrigin:
        """Return the FieldOrigin for *path*, raising KeyError if absent."""
        return self._index[path]

    def __contains__(self, path: object) -> bool:
        """Report whether *path* is present among explained entries."""
        return isinstance(path, str) and path in self._index

    @overload
    def get(self, path: str, default: None = None) -> FieldOrigin | None: ...

    @overload
    def get(self, path: str, default: _DefaultT) -> FieldOrigin | _DefaultT: ...

    def get(self, path: str, default: _DefaultT | None = None) -> FieldOrigin | _DefaultT | None:
        """Return the FieldOrigin for *path*, or *default* if absent."""
        return self._index.get(path, default)

    @override
    def __str__(self) -> str:
        """Render each leaf on one line with its value, winning source or default, and shadowed trail."""
        return "\n".join(_format_entry(entry) for entry in self.entries)


@dataclass(frozen=True)
class ResolutionOutcome(Generic[_T_co]):
    """Validated value paired with its schema, metadata, merged snapshot, and secret paths (ADR 0043, 0056)."""

    schema: type[_T_co]
    value: _T_co
    metadata: FieldAnnotations
    snapshot: ResolvedSnapshot
    secrets: frozenset[str]


@dataclass(frozen=True)
class _LeafOrigin:
    """Winning source and shadowed override trail for a single leaf path."""

    source: str | None
    shadowed: tuple[str, ...] = ()


def build_explanation(outcome: ResolutionOutcome[_T_co]) -> Explanation[_T_co]:
    """Project a ResolutionOutcome into an Explanation (ADR 0043, 0055, 0056).

    For typed schemas, emits every leaf present on the validated value (marking schema defaults
    with source=None) and masks Pydantic Secret* fields. Parent paths of dict or Optional-model
    fields with deeper provenance entries are suppressed, while secret mappings stay collapsed
    and masked as one entry. For schemaless resolution, emits every leaf in the merged snapshot.
    """
    if outcome.schema is SchemalessConfig:
        schemaless_entries: tuple[FieldOrigin, ...] = tuple(
            _schemaless_entry(path, source, outcome.snapshot)
            for path, source in sorted(outcome.snapshot.provenance.items())
        )
        return Explanation(value=outcome.value, entries=schemaless_entries)
    return Explanation(value=outcome.value, entries=_build_typed_entries(outcome))


def _build_typed_entries(outcome: ResolutionOutcome[object]) -> tuple[FieldOrigin, ...]:
    """Project every visible leaf of a typed schema outcome into FieldOrigin entries."""
    provenance_keys: set[str] = set(outcome.snapshot.provenance)
    schema_leaves: frozenset[str] = leaf_paths(outcome.metadata)
    leaf_selection: list[str] = _select_leaf_paths(schema_leaves, provenance_keys, outcome.secrets, outcome.snapshot)
    resolved_entries: list[FieldOrigin] = []
    for path in leaf_selection:
        segments: tuple[str, ...] = _snapshot_segments(path, outcome.snapshot)
        hit: LookupHit | None = _read_resolved_path(outcome.value, segments)
        if hit is None:
            continue
        is_secret: bool = path in outcome.secrets or is_secret_value(hit.value)
        display_value: object = _mask_if_secret(hit.value, is_secret=is_secret)
        origin: _LeafOrigin = _resolve_leaf_origin(path, outcome.snapshot, is_secret=is_secret)
        resolved_entries.append(
            FieldOrigin(
                path=path,
                value=display_value,
                source=origin.source,
                shadowed=origin.shadowed,
                is_secret=is_secret,
            ),
        )
    return tuple(resolved_entries)


def _select_leaf_paths(
    schema_leaves: frozenset[str],
    provenance_keys: set[str],
    secrets: frozenset[str],
    snapshot: ResolvedSnapshot,
) -> list[str]:
    """Compute sorted leaf paths without parent/child duplication or secret-subtree expansion."""
    provenance_ancestors: frozenset[str] = _snapshot_ancestors(provenance_keys, snapshot)
    selected: set[str] = set()
    for path in schema_leaves | provenance_keys:
        if secrets and _snapshot_ancestors((path,), snapshot) & secrets:
            continue
        if path not in secrets and path in provenance_ancestors:
            continue
        selected.add(path)
    return sorted(selected)


def _snapshot_segments(path: str, snapshot: ResolvedSnapshot) -> tuple[str, ...]:
    """Return exact key segments recorded for *path* in *snapshot*, falling back to dot splitting."""
    recorded: tuple[str, ...] | None = snapshot.segments.get(path)
    return recorded if recorded is not None else tuple(path.split("."))


def _snapshot_ancestors(paths: Iterable[str], snapshot: ResolvedSnapshot) -> frozenset[str]:
    """Return strict dotted ancestor paths derived from exact key segments in *snapshot*."""
    ancestors: set[str] = set()
    for path in paths:
        segments: tuple[str, ...] = _snapshot_segments(path, snapshot)
        for depth in range(1, len(segments)):
            ancestors.add(".".join(segments[:depth]))
    return frozenset(ancestors)


def _resolve_leaf_origin(
    path: str,
    snapshot: ResolvedSnapshot,
    *,
    is_secret: bool,
) -> _LeafOrigin:
    """Resolve the winning source and shadowed trail for *path*, collapsing secret subtrees."""
    direct: str | None = snapshot.provenance.get(path)
    if direct is not None or not is_secret:
        return _LeafOrigin(source=direct, shadowed=snapshot.shadowed.get(path, ()))
    return _collapse_subtree_origin(path, snapshot)


def _collapse_subtree_origin(path: str, snapshot: ResolvedSnapshot) -> _LeafOrigin:
    """Aggregate winning source and shadowed trail across a collapsed secret mapping subtree."""
    child_paths: list[str] = [key for key in snapshot.provenance if path in _snapshot_ancestors((key,), snapshot)]
    if not child_paths:
        return _LeafOrigin(source=None)
    winner: str = snapshot.provenance[child_paths[-1]]
    prior_sources: list[str] = []
    for child_path in child_paths:
        prior_sources.extend(snapshot.shadowed.get(child_path, ()))
    for child_path in child_paths[:-1]:
        prior_sources.append(snapshot.provenance[child_path])
    shadowed: tuple[str, ...] = tuple(dict.fromkeys(source for source in prior_sources if source != winner))
    return _LeafOrigin(source=winner, shadowed=shadowed)


def _schemaless_entry(path: str, source: str, snapshot: ResolvedSnapshot) -> FieldOrigin:
    """Build a FieldOrigin entry for one leaf in a schemaless ResolvedSnapshot."""
    hit: LookupHit | None = read_mapping_path(snapshot.merged, _snapshot_segments(path, snapshot))
    merged_value: object = None if hit is None else hit.value
    return FieldOrigin(
        path=path,
        value=merged_value,
        source=source,
        shadowed=snapshot.shadowed.get(path, ()),
        is_secret=False,
    )


def _read_resolved_path(root: object, segments: Sequence[str]) -> LookupHit | None:
    """Read a dotted path across model/dataclass fields, mappings, or instance attributes.

    Restricts lookup on BaseModel and dataclass instances to declared fields (plus BaseModel
    model_extra) so dropped keys sharing a method name never resolve to bound methods.
    """
    if not segments:
        return None
    current: object = root
    for segment in segments:
        step: LookupHit | None = _read_segment(current, segment)
        if step is None:
            return None
        current = step.value
    return LookupHit(value=current)


def _read_segment(current: object, segment: str) -> LookupHit | None:
    """Read a single path *segment* from a mapping, BaseModel, dataclass, or object attribute."""
    if is_object_mapping(current):
        return __read_object_mapping_segment(current=current, segment=segment)

    if isinstance(current, BaseModel):
        return __read_pydantic_segment(current=current, segment=segment)

    if dataclasses.is_dataclass(current) and not isinstance(current, type):
        return __read_dataclass_segment(current=current, segment=segment)

    instance_attributes: object = getattr(current, "__dict__", None)
    if is_object_dict(instance_attributes) and segment in instance_attributes:
        return LookupHit(value=instance_attributes[segment])
    return None


def __read_object_mapping_segment(current: Mapping[Any, Any], segment: str) -> LookupHit | None:
    """Read a single path *segment* from a Mapping."""
    if segment not in current:
        return None
    return LookupHit(value=current[segment])


def __read_pydantic_segment(current: BaseModel, segment: str) -> LookupHit | None:
    """Read a single path *segment* from a pydantic BaseModel."""
    if segment in type(current).model_fields:
        field_value: object = cast("object", getattr(current, segment, _MISSING))
        return None if field_value is _MISSING else LookupHit(value=field_value)
    extras: dict[str, Any] | None = current.model_extra
    if extras is not None and segment in extras:
        return LookupHit(value=cast("object", extras[segment]))
    return None


def __read_dataclass_segment(current: DataclassInstance, segment: str) -> LookupHit | None:
    """Read a single path *segment* from a dataclass instance."""
    field_names: set[str] = {dataclass_field.name for dataclass_field in dataclasses.fields(current)}
    if segment in field_names:
        dc_value: object = cast("object", getattr(current, segment, _MISSING))
        return None if dc_value is _MISSING else LookupHit(value=dc_value)
    return None


def _mask_if_secret(value: object, *, is_secret: bool) -> object:
    """Return SECRET_MASK for non-None secret values, else return *value* unchanged."""
    if not is_secret:
        return value
    return None if value is None else SECRET_MASK


def _format_entry(entry: FieldOrigin) -> str:
    """Format one FieldOrigin as a single human-readable line."""
    origin: str = _DEFAULT_SOURCE_LABEL if entry.source is None else f"from {entry.source}"
    if entry.shadowed:
        overridden: str = ", ".join(entry.shadowed)
        origin = f"{origin}, overriding {overridden}"
    return f"{entry.path} = {entry.value!r}  ({origin})"
