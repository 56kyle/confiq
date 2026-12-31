"""Primary color-agnostic configuration resolution pipeline (ADR 0035, 0049)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

from pydantic import ValidationError

from confiq._bind import ContributedEntry
from confiq._bind import bind_sources
from confiq._bind import validate_source_aliases
from confiq._explain import ResolutionOutcome
from confiq._explain import build_explanation
from confiq._field import ConfigField
from confiq._hookspecs import make_plugin_manager
from confiq._hookspecs import resolve_schema_adapter
from confiq._merge import merge_sources
from confiq._paths import copy_str_keyed_mapping
from confiq._paths import read_mapping_path
from confiq._paths import write_mapping_path
from confiq._schemaless import SchemalessConfig
from confiq.adapter._path_table import secret_paths
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ConfiqError
from confiq.exceptions import ErrorContext
from confiq.exceptions import MissingConfigError
from confiq.exceptions import SchemaError
from confiq.exceptions import SourceError
from confiq.exceptions import join_error_location
from confiq.source._source import AsyncSource
from confiq.source._source import BindingSource
from confiq.source._source import Source
from confiq.source._source import SyncSource


if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from typing import NoReturn

    import pluggy
    from pydantic_core import ErrorDetails

    from confiq._explain import Explanation
    from confiq._merge import FetchedEntry
    from confiq._merge import ResolvedSnapshot
    from confiq._paths import LookupHit
    from confiq._types import FieldAnnotations
    from confiq._types import Plugins
    from confiq._types import Provenance
    from confiq._types import T
    from confiq.adapter._schema_adapter import SchemaAdapter
    from confiq.source._source import SyncCapableSource


_SourceT = TypeVar("_SourceT", bound=Source)
_EMPTY_SECRETS: frozenset[str] = frozenset()
_REDACTED_ERROR_MESSAGE: str = "invalid value (details redacted)"


@dataclass(frozen=True)
class _FieldParser:
    """Dotted leaf path paired with its configured string parser callable."""

    path: str
    parser: Callable[[str], object]


@dataclass(frozen=True)
class _ParserFailure:
    """Single leaf path paired with the exception raised by its ConfigField parser."""

    path: str
    error: Exception


def resolve(
    schema: type[T],
    sources: Sequence[SyncCapableSource],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T:
    """Run the synchronous resolution pipeline and return the validated config (design.md §6.2)."""
    contributed: list[ContributedEntry] = _fetch_sync(sources, profile)
    return _resolve_from_fetched(schema, contributed, plugins).value


async def resolve_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T:
    """Run the asynchronous resolution pipeline over the shared color-agnostic core (ADR 0035, 0047)."""
    contributed: list[ContributedEntry] = await _fetch_async(sources, profile)
    return _resolve_from_fetched(schema, contributed, plugins).value


def resolve_with_explanation(
    schema: type[T],
    sources: Sequence[SyncCapableSource],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]:
    """Run the synchronous pipeline and project the retained snapshot into an Explanation (ADR 0056)."""
    contributed: list[ContributedEntry] = _fetch_sync(sources, profile)
    return build_explanation(_resolve_from_fetched(schema, contributed, plugins))


async def resolve_with_explanation_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]:
    """Run the asynchronous pipeline and project the retained snapshot into an Explanation (ADR 0056)."""
    contributed: list[ContributedEntry] = await _fetch_async(sources, profile)
    return build_explanation(_resolve_from_fetched(schema, contributed, plugins))


def _fetch_sync(
    sources: Sequence[SyncCapableSource],
    profile: str | None,
) -> list[ContributedEntry]:
    """Filter sync-capable *sources* by *profile* and fetch every remaining source synchronously."""
    filtered: list[SyncCapableSource] = _filter_by_profile(sources, profile)
    return [_fetch_one_sync(source) for source in filtered]


async def _fetch_async(sources: Sequence[Source], profile: str | None) -> list[ContributedEntry]:
    """Verify sources, filter by *profile*, and gather fetches concurrently in list order (ADR 0047)."""
    validated: tuple[Source, ...] = require_source_sequence(sources)
    filtered: list[Source] = _filter_by_profile(validated, profile)
    fetches: list[Awaitable[ContributedEntry]] = [_fetch_one_async(source) for source in filtered]
    results: list[ContributedEntry] = list(await asyncio.gather(*fetches))
    return results


def _fetch_one_sync(source: SyncCapableSource) -> ContributedEntry:
    """Fetch one sync-capable source, deferring BindingSources to the bind step (ADR 0049)."""
    if isinstance(source, BindingSource):
        return ContributedEntry(source, None)
    return ContributedEntry(source, _validate_fetched_mapping(source.name, source.fetch()))


async def _fetch_one_async(source: Source) -> ContributedEntry:
    """Fetch one source by color: await AsyncSource, call SyncSource inline, defer BindingSource (ADR 0013)."""
    if isinstance(source, BindingSource):
        return ContributedEntry(source, None)
    raw_data: object
    if isinstance(source, AsyncSource):
        raw_data = await source.fetch_async()
    elif isinstance(source, SyncSource):
        raw_data = source.fetch()
    else:
        raise ConfiqError(
            f"{source.name}: source implements neither fetch(), fetch_async(), nor raw bindings; "
            + "implement fetch(), fetch_async(), or expose it as a binding source.",
        )
    return ContributedEntry(source, _validate_fetched_mapping(source.name, raw_data))


def _validate_fetched_mapping(source_name: str, data: object) -> dict[str, Any]:
    """Verify a fetched source payload is a str-keyed mapping, wrapping failures in SourceError."""
    try:
        return copy_str_keyed_mapping(data)
    except ValueError as error:
        raise SourceError(source_name, str(error)) from error


def _resolve_from_fetched(
    schema: type[T],
    contributed: list[ContributedEntry],
    plugins: Plugins,
) -> ResolutionOutcome[T]:
    """Run the color-agnostic core: adapt, validate aliases, bind, merge, coerce, and validate (ADR 0035, 0049)."""
    manager: pluggy.PluginManager = make_plugin_manager(plugins)
    adapter: SchemaAdapter[T] = resolve_schema_adapter(manager, schema)
    metadata: FieldAnnotations = adapter.field_annotations()
    secrets: frozenset[str] = secret_paths(schema)
    if schema is not SchemalessConfig:
        validate_source_aliases(contributed, metadata)
    bound: list[FetchedEntry] = bind_sources(contributed, metadata)
    snapshot: ResolvedSnapshot = merge_sources(bound)
    coerced: Mapping[str, Any] = parse_configured_fields(snapshot.merged, metadata, snapshot.provenance, secrets)
    value: T = _validate(adapter, coerced, snapshot.provenance, secrets, segments=snapshot.segments)
    return ResolutionOutcome(
        schema=schema,
        value=value,
        metadata=metadata,
        snapshot=snapshot,
        secrets=secrets,
    )


def _filter_by_profile(sources: Sequence[_SourceT], profile: str | None) -> list[_SourceT]:
    """Keep untagged sources and sources matching *profile*; drop tagged sources when *profile* is None (ADR 0015)."""
    return [source for source in sources if source.profile is None or source.profile == profile]


def parse_configured_fields(
    merged: Mapping[str, Any],
    metadata: FieldAnnotations,
    provenance: Provenance,
    secrets: frozenset[str] = _EMPTY_SECRETS,
    *,
    only_source: str | None = None,
) -> Mapping[str, Any]:
    """Coerce string leaves via ConfigField parsers on a deep copy, aggregating all failures (ADR 0029, 0045).

    When *only_source* is provided, only paths whose winning *provenance* equals *only_source*
    are coerced so already-validated base values are never double-parsed.
    """
    parsers: tuple[_FieldParser, ...] = _collect_parsers(metadata)
    if not parsers:
        return merged
    coerced: dict[str, Any] = deepcopy(dict(merged))
    failures: list[_ParserFailure] = []
    for entry in parsers:
        if only_source is not None and provenance.get(entry.path) != only_source:
            continue
        segments: list[str] = entry.path.split(".")
        hit: LookupHit | None = read_mapping_path(coerced, segments)
        if hit is None or not isinstance(hit.value, str):
            continue
        try:
            parsed: object = entry.parser(hit.value)
        except Exception as error:  # noqa: BLE001  # arbitrary user parser; BaseException still propagates
            failures.append(_ParserFailure(path=entry.path, error=error))
            continue
        write_mapping_path(coerced, segments, parsed)
    if failures:
        _raise_parser_errors(failures, provenance, secrets)
    return coerced


def _collect_parsers(metadata: FieldAnnotations) -> tuple[_FieldParser, ...]:
    """Extract every field path declaring a ConfigField parser from *metadata*."""
    collected: list[_FieldParser] = []
    for path, extras in metadata.items():
        config_field: ConfigField | None = _find_config_field(extras, path=path)
        if config_field is not None and config_field.parser is not None:
            collected.append(_FieldParser(path=path, parser=config_field.parser))
    return tuple(collected)


def _raise_parser_errors(
    failures: Sequence[_ParserFailure],
    provenance: Provenance,
    secrets: frozenset[str],
) -> NoReturn:
    """Raise one ConfigValidationError bundling all parser failures, redacting secret originals (ADR 0055)."""
    contexts: tuple[ErrorContext, ...] = tuple(
        ErrorContext(
            field_path=failure.path,
            sources=_sources_for(provenance, failure.path),
            message=(_REDACTED_ERROR_MESSAGE if _touches_secret(failure.path, secrets) else str(failure.error)),
        )
        for failure in failures
    )
    touches_secret: bool = any(_touches_secret(failure.path, secrets) for failure in failures)
    if touches_secret:
        raise ConfigValidationError(contexts, original=None) from None
    first_error: Exception = failures[0].error
    raise ConfigValidationError(contexts, original=first_error) from first_error


def _validate(
    adapter: SchemaAdapter[T],
    coerced: Mapping[str, Any],
    provenance: Provenance,
    secrets: frozenset[str] = _EMPTY_SECRETS,
    *,
    segments: Mapping[str, tuple[str, ...]] | None = None,
) -> T:
    """Validate *coerced* through *adapter*, translating Pydantic ValidationError into confiq errors (ADR 0029)."""
    try:
        return adapter.validate(coerced)
    except ValidationError as error:
        _raise_translated_validation_error(error, provenance, secrets, segments=segments)


def _raise_translated_validation_error(
    error: ValidationError,
    provenance: Provenance,
    secrets: frozenset[str],
    *,
    segments: Mapping[str, tuple[str, ...]] | None = None,
) -> NoReturn:
    """Translate a Pydantic ValidationError into MissingConfigError or ConfigValidationError (ADR 0029, 0055)."""
    details: list[ErrorDetails] = error.errors()
    contexts: tuple[ErrorContext, ...] = tuple(
        _error_context_for(detail, provenance, secrets, segments=segments) for detail in details
    )
    may_expose: bool = any(error_may_expose_secret(context.field_path, secrets) for context in contexts)
    all_missing: bool = all(detail["type"] == "missing" for detail in details)
    if all_missing:
        if may_expose:
            raise MissingConfigError(contexts) from None
        raise MissingConfigError(contexts) from error
    if may_expose:
        raise ConfigValidationError(contexts, original=None) from None
    raise ConfigValidationError(contexts, original=error) from error


def _error_context_for(
    detail: ErrorDetails,
    provenance: Provenance,
    secrets: frozenset[str],
    *,
    segments: Mapping[str, tuple[str, ...]] | None = None,
) -> ErrorContext:
    """Build one ErrorContext with dotted path, provenance sources, and a secret-safe message."""
    field_path: str = join_error_location(detail["loc"])
    loc_segments: tuple[str, ...] = tuple(str(part) for part in detail["loc"])
    return ErrorContext(
        field_path=field_path,
        sources=_sources_for(provenance, field_path, loc_segments=loc_segments, segments=segments),
        message=safe_validation_message(detail, field_path, secrets),
    )


def safe_validation_message(
    detail: ErrorDetails,
    field_path: str,
    secrets: frozenset[str],
) -> str:
    """Return a secret-safe diagnostic message for one Pydantic error detail (ADR 0055).

    Preserves Pydantic's error message for missing fields and non-secret paths (including
    root @model_validator failures), while redacting non-missing errors directly on or beneath
    a secret path so custom validators cannot echo raw secret input.
    """
    if detail["type"] != "missing" and _touches_secret(field_path, secrets):
        return _REDACTED_ERROR_MESSAGE
    return detail["msg"]


def error_may_expose_secret(field_path: str, secrets: frozenset[str]) -> bool:
    """Report whether a validation error at *field_path* could expose a secret via Pydantic input_value (ADR 0055).

    Covers root/top-level errors (whose input_value is the root mapping), errors on or beneath
    a secret path, ancestor errors containing a secret, and sibling errors inside a parent
    mapping that holds a secret.
    """
    if not secrets:
        return False
    if not field_path or "." not in field_path:
        return True
    parent_prefix: str = f"{field_path.rpartition('.')[0]}."
    for secret in secrets:
        if field_path == secret or field_path.startswith(f"{secret}.") or secret.startswith(f"{field_path}."):
            return True
        if secret.startswith(parent_prefix):
            return True
    return False


def _touches_secret(field_path: str, secrets: frozenset[str]) -> bool:
    """Report whether a validation or parser failure path names or lies beneath a secret field (ADR 0055)."""
    return any(field_path == secret or field_path.startswith(f"{secret}.") for secret in secrets)


def require_source_sequence(sources: object) -> tuple[Source, ...]:
    """Verify *sources* is a non-string iterable of Source instances and return them as a tuple."""
    if isinstance(sources, (str, bytes)) or not isinstance(sources, Iterable):
        raise TypeError(f"expected a sequence of Source instances, got {type(sources).__name__}.")
    validated: list[Source] = []
    for entry in sources:
        if not isinstance(entry, Source):
            missing: list[str] = [attr for attr in ("name", "profile") if not hasattr(entry, attr)]
            detail: str = (
                f" (missing required attribute(s): {', '.join(repr(attr) for attr in missing)})" if missing else ""
            )
            raise TypeError(f"expected a Source in sources, got {type(entry).__name__}{detail}.")
        validated.append(entry)
    return tuple(validated)


def select_sync_sources(
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    alternative: str,
    action: str = "resolved",
) -> tuple[SyncCapableSource, ...]:
    """Validate *sources*, filter by *profile*, and narrow participating sources to SyncCapableSource, rejecting non-Source, async-only, or unfetchable entries (design.md §13, ADR 0067)."""
    validated: tuple[Source, ...] = require_source_sequence(sources)
    participating: list[Source] = _filter_by_profile(validated, profile)
    sync_sources: list[SyncCapableSource] = []
    for source in participating:
        if isinstance(source, (BindingSource, SyncSource)):
            sync_sources.append(source)
        elif isinstance(source, AsyncSource):
            raise AsyncRequiredError(
                f"{source.name}: source is async-only and cannot be {action} synchronously; "
                + f"call {alternative} instead.",
            )
        else:
            raise ConfiqError(
                f"{source.name}: source implements neither fetch() nor raw bindings; "
                + "implement fetch() or expose it as a binding source.",
            )
    return tuple(sync_sources)


def _find_config_field(extras: Sequence[object], *, path: str) -> ConfigField | None:
    """Return the sole ConfigField in an Annotated path's *extras*, or None; raise SchemaError on duplicates."""
    matches: list[ConfigField] = [extra for extra in extras if isinstance(extra, ConfigField)]
    if len(matches) > 1:
        raise SchemaError(f"field {path!r} declares multiple ConfigField markers; declare at most one.")
    return matches[0] if matches else None


def _sources_for(
    provenance: Provenance,
    field_path: str,
    *,
    loc_segments: tuple[str, ...] | None = None,
    segments: Mapping[str, tuple[str, ...]] | None = None,
) -> tuple[str, ...]:
    """Return winning source name(s) for *field_path*, falling back to exact descendants for section errors."""
    if not field_path:
        return ()
    origin: str | None = provenance.get(field_path)
    if origin is not None:
        if segments is not None and loc_segments is not None:
            recorded: tuple[str, ...] | None = segments.get(field_path)
            if recorded is not None and recorded != loc_segments:
                origin = None
        if origin is not None:
            return (origin,)
    target_segments: tuple[str, ...] = loc_segments if loc_segments is not None else tuple(field_path.split("."))
    depth: int = len(target_segments)
    prefix: str = f"{field_path}."
    descendant_sources: list[str] = []
    for path, source in provenance.items():
        if segments is not None and path in segments:
            entry_segments: tuple[str, ...] = segments[path]
            if len(entry_segments) > depth and entry_segments[:depth] == target_segments:
                descendant_sources.append(source)
        elif path.startswith(prefix):
            descendant_sources.append(source)
    return tuple(dict.fromkeys(descendant_sources))
