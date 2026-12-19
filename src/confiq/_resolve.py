"""Primary color-agnostic configuration resolution pipeline (ADR 0035, 0049)."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar
from typing import cast

from pydantic import ValidationError

from confiq._bind import ContributedEntry
from confiq._bind import bind_sources
from confiq._bind import validate_source_aliases
from confiq._explain import ExplanationInput
from confiq._explain import build_explanation
from confiq._field import ConfigField
from confiq._hookspecs import make_plugin_manager
from confiq._hookspecs import resolve_schema_adapter
from confiq._merge import merge_sources
from confiq._paths import insert_mapping_path
from confiq._paths import read_mapping_path
from confiq.adapter._path_table import secret_paths
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ConfiqError
from confiq.exceptions import ErrorContext
from confiq.exceptions import MissingConfigError
from confiq.exceptions import join_error_location
from confiq.source._source import AsyncSource
from confiq.source._source import BindingSource
from confiq.source._source import Source
from confiq.source._source import SyncSource


if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from typing import NoReturn

    import pluggy
    from pydantic_core import ErrorDetails

    from confiq._explain import Explanation
    from confiq._merge import FetchedEntry
    from confiq._merge import ResolvedSnapshot
    from confiq._paths import LookupHit
    from confiq._schemaless import SchemalessConfig
    from confiq._types import FieldAnnotations
    from confiq._types import Plugins
    from confiq._types import Provenance
    from confiq._types import T
    from confiq.adapter._schema_adapter import SchemaAdapter
    from confiq.source._source import SyncCapable


_SourceT = TypeVar("_SourceT", bound=Source)
_EMPTY_SECRETS: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _ResolutionOutcome:
    """Validated value paired with retained snapshot and schema metadata (ADR 0043, 0056)."""

    value: object
    snapshot: ResolvedSnapshot
    metadata: FieldAnnotations
    secrets: frozenset[str]


@dataclass(frozen=True)
class _ParserFailure:
    """Single leaf path paired with the exception raised by its ConfigField parser."""

    path: str
    error: Exception


def resolve(
    schema: type[T] | None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Run the synchronous resolution pipeline and return the validated config (design.md §6.2)."""
    contributed: list[ContributedEntry] = _fetch_sync(sources, profile, async_alternative="load_async()")
    outcome: _ResolutionOutcome = _resolve_from_fetched(schema, contributed, plugins)
    return cast("T | SchemalessConfig", outcome.value)


async def resolve_async(
    schema: type[T] | None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Run the asynchronous resolution pipeline over the shared color-agnostic core (ADR 0035, 0047)."""
    contributed: list[ContributedEntry] = await _fetch_async(sources, profile)
    outcome: _ResolutionOutcome = _resolve_from_fetched(schema, contributed, plugins)
    return cast("T | SchemalessConfig", outcome.value)


def resolve_with_explanation(
    schema: type[T] | None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T | SchemalessConfig]:
    """Run the synchronous pipeline and project the retained snapshot into an Explanation (ADR 0056)."""
    contributed: list[ContributedEntry] = _fetch_sync(sources, profile, async_alternative="explain_async()")
    outcome: _ResolutionOutcome = _resolve_from_fetched(schema, contributed, plugins)
    return _project_explanation(schema, outcome)


async def resolve_with_explanation_async(
    schema: type[T] | None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T | SchemalessConfig]:
    """Run the asynchronous pipeline and project the retained snapshot into an Explanation (ADR 0056)."""
    contributed: list[ContributedEntry] = await _fetch_async(sources, profile)
    outcome: _ResolutionOutcome = _resolve_from_fetched(schema, contributed, plugins)
    return _project_explanation(schema, outcome)


def _fetch_sync(
    sources: Sequence[SyncCapable],
    profile: str | None,
    *,
    async_alternative: str,
) -> list[ContributedEntry]:
    """Reject async-only sources, filter by *profile*, and fetch every remaining source synchronously."""
    assert_no_async_sources(sources, alternative=async_alternative)
    filtered: list[SyncCapable] = _filter_by_profile(sources, profile)
    return [_fetch_one_sync(source) for source in filtered]


async def _fetch_async(sources: Sequence[Source], profile: str | None) -> list[ContributedEntry]:
    """Filter by *profile* and gather all source fetches concurrently while preserving list order (ADR 0047)."""
    filtered: list[Source] = _filter_by_profile(sources, profile)
    fetches: list[Awaitable[ContributedEntry]] = [_fetch_one_async(source) for source in filtered]
    results: list[ContributedEntry] = list(await asyncio.gather(*fetches))
    return results


def _project_explanation(
    schema: type[T] | None,
    outcome: _ResolutionOutcome,
) -> Explanation[T | SchemalessConfig]:
    """Convert an internal _ResolutionOutcome into a public Explanation."""
    explanation_input: ExplanationInput[T | SchemalessConfig] = ExplanationInput(
        schema=schema,
        value=cast("T | SchemalessConfig", outcome.value),
        metadata=outcome.metadata,
        snapshot=outcome.snapshot,
        secrets=outcome.secrets,
    )
    return build_explanation(explanation_input)


def _fetch_one_sync(source: Source) -> ContributedEntry:
    """Fetch one source synchronously, deferring BindingSources to the bind step (ADR 0049)."""
    if isinstance(source, BindingSource):
        return ContributedEntry(source, None)
    if isinstance(source, SyncSource):
        return ContributedEntry(source, source.fetch())
    raise ConfiqError(
        f"{source.name}: source implements neither fetch() nor raw bindings; "
        + "implement fetch() or expose it as a binding source.",
    )


async def _fetch_one_async(source: Source) -> ContributedEntry:
    """Fetch one source by color: await AsyncSource, call SyncSource inline, defer BindingSource (ADR 0013)."""
    if isinstance(source, BindingSource):
        return ContributedEntry(source, None)
    data: Mapping[str, Any]
    if isinstance(source, AsyncSource):
        data = await source.fetch_async()
    elif isinstance(source, SyncSource):
        data = source.fetch()
    else:
        raise ConfiqError(
            f"{source.name}: source implements neither fetch() nor fetch_async(); implement fetch() or fetch_async().",
        )
    return ContributedEntry(source, data)


def _resolve_from_fetched(
    schema: type[T] | None,
    contributed: list[ContributedEntry],
    plugins: Plugins,
) -> _ResolutionOutcome:
    """Run the color-agnostic core: adapt, validate aliases, bind, merge, coerce, and validate (ADR 0035, 0049)."""
    manager: pluggy.PluginManager = make_plugin_manager(plugins)
    adapter: SchemaAdapter[Any] = resolve_schema_adapter(manager, schema)
    metadata: FieldAnnotations = adapter.field_metadata()
    secrets: frozenset[str] = secret_paths(schema)
    if schema is not None:
        validate_source_aliases(contributed, metadata)
    bound: list[FetchedEntry] = bind_sources(contributed, metadata)
    snapshot: ResolvedSnapshot = merge_sources(bound)
    coerced: dict[str, Any] = _apply_parsers(snapshot.merged, metadata, snapshot.provenance, secrets)
    value: object = _validate(adapter, coerced, snapshot.provenance, secrets)
    return _ResolutionOutcome(value=value, snapshot=snapshot, metadata=metadata, secrets=secrets)


def _filter_by_profile(sources: Sequence[_SourceT], profile: str | None) -> list[_SourceT]:
    """Keep every source when *profile* is None, else keep only untagged and matching-profile sources."""
    if profile is None:
        return list(sources)
    return [source for source in sources if source.profile is None or source.profile == profile]


def _apply_parsers(
    merged: Mapping[str, Any],
    metadata: FieldAnnotations,
    provenance: Provenance,
    secrets: frozenset[str] = _EMPTY_SECRETS,
) -> dict[str, Any]:
    """Coerce string leaves via ConfigField parsers on a deep copy, aggregating all failures (ADR 0029, 0045)."""
    coerced: dict[str, Any] = deepcopy(dict(merged))
    failures: list[_ParserFailure] = []
    for path, extras in metadata.items():
        config_field: ConfigField | None = _find_config_field(extras)
        if config_field is None or config_field.parser is None:
            continue
        segments: list[str] = path.split(".")
        hit: LookupHit | None = read_mapping_path(coerced, segments)
        if hit is None or not isinstance(hit.value, str):
            continue
        try:
            parsed: object = config_field.parser(hit.value)
        except Exception as error:  # noqa: BLE001  # arbitrary user parser; BaseException still propagates
            failures.append(_ParserFailure(path=path, error=error))
            continue
        insert_mapping_path(coerced, segments, parsed)
    if failures:
        _raise_parser_errors(failures, provenance, secrets)
    return coerced


def _raise_parser_errors(
    failures: Sequence[_ParserFailure],
    provenance: Provenance,
    secrets: frozenset[str],
) -> NoReturn:
    """Raise one ConfigValidationError bundling all parser failures, redacting secret originals (ADR 0055)."""
    contexts: tuple[ErrorContext, ...] = tuple(
        ErrorContext(field_path=failure.path, sources=_sources_for(provenance, failure.path))
        for failure in failures
    )
    touches_secret: bool = any(_touches_secret(failure.path, secrets) for failure in failures)
    original: Exception | None = None if touches_secret else failures[0].error
    raise ConfigValidationError(contexts, original=original)


def _validate(
    adapter: SchemaAdapter[Any],
    coerced: Mapping[str, Any],
    provenance: Provenance,
    secrets: frozenset[str] = _EMPTY_SECRETS,
) -> object:
    """Validate *coerced* through *adapter*, translating Pydantic ValidationError into confiq errors (ADR 0029)."""
    try:
        return adapter.validate(coerced)  # pyright: ignore[reportAny]  # schema-erased adapter (SchemaAdapter[Any])
    except ValidationError as error:
        _raise_translated_validation_error(error, provenance, secrets)


def _raise_translated_validation_error(
    error: ValidationError,
    provenance: Provenance,
    secrets: frozenset[str],
) -> NoReturn:
    """Translate a Pydantic ValidationError into MissingConfigError or ConfigValidationError (ADR 0029, 0055)."""
    details: list[ErrorDetails] = error.errors()
    contexts: tuple[ErrorContext, ...] = tuple(_error_context_for(detail, provenance) for detail in details)
    may_expose: bool = any(error_may_expose_secret(context.field_path, secrets) for context in contexts)
    all_missing: bool = all(detail["type"] == "missing" for detail in details)
    if all_missing:
        if may_expose:
            raise MissingConfigError(contexts) from None
        raise MissingConfigError(contexts) from error
    if may_expose:
        raise ConfigValidationError(contexts, original=None) from None
    raise ConfigValidationError(contexts, original=error) from error


def _error_context_for(detail: ErrorDetails, provenance: Provenance) -> ErrorContext:
    """Build one ErrorContext by joining the Pydantic error location and looking up its provenance."""
    field_path: str = join_error_location(detail["loc"])
    return ErrorContext(field_path=field_path, sources=_sources_for(provenance, field_path))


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
    """Report whether a parser failure path names or lies beneath a secret field (ADR 0055)."""
    return any(field_path == secret or field_path.startswith(f"{secret}.") for secret in secrets)


def assert_no_async_sources(
    sources: Sequence[Source],
    *,
    alternative: str = "load_async()",
    action: str = "resolved",
) -> None:
    """Raise ConfiqError naming *alternative* if any source in *sources* is async-only (design.md §13)."""
    for source in sources:
        if isinstance(source, AsyncSource) and not isinstance(source, SyncSource):
            raise ConfiqError(
                f"{source.name}: source is async-only and cannot be {action} synchronously; "
                + f"call {alternative} instead.",
            )


def _find_config_field(extras: Sequence[object]) -> ConfigField | None:
    """Return the first ConfigField in an Annotated path's *extras*, or None."""
    for extra in extras:
        if isinstance(extra, ConfigField):
            return extra
    return None


def _sources_for(provenance: Provenance, field_path: str) -> tuple[str, ...]:
    """Return a single-element tuple naming the winning source for *field_path*, or an empty tuple."""
    origin: str | None = provenance.get(field_path)
    return () if origin is None else (origin,)
