"""Public configuration loading, spec composition, and explanation entry points."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic

from confiq._paths import expand_dotted_overrides
from confiq._resolve import require_source_sequence
from confiq._resolve import require_sync_sources
from confiq._resolve import resolve
from confiq._resolve import resolve_async
from confiq._resolve import resolve_with_explanation
from confiq._resolve import resolve_with_explanation_async
from confiq._schemaless import SchemalessConfig
from confiq._types import Plugins
from confiq._types import T
from confiq.source._memory import MemorySource


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq._explain import Explanation
    from confiq.source._source import Source
    from confiq.source._source import SyncCapableSource


_OVERRIDES_SOURCE_NAME: str = "overrides"
_SPEC_SCHEMALESS_HINT: str = "pass SchemalessConfig or use ResolutionSpec.schemaless() for schemaless specs"
_ENTRY_SCHEMALESS_HINT: str = "pass SchemalessConfig for schemaless resolution"


@dataclass(frozen=True)
class ResolutionSpec(Generic[T]):
    """Immutable bundle of schema, ordered sources, profile, and plugins (ADR 0061, 0062).

    ``sources`` are ordered from **lowest to highest precedence**: later sources override
    earlier ones at each leaf (nested dicts deep-merge; lists replace wholesale). Pass
    ``SchemalessConfig`` (or call ``ResolutionSpec.schemaless()``) for untyped resolution.
    Coerces ``sources`` and ``plugins`` to tuples in ``__post_init__`` so external list
    mutations cannot alter a frozen spec. Compose derived specs with ``with_sources()``
    and ``with_overrides()``, and call ``load()``, ``load_async()``, ``explain()``, or
    ``explain_async()`` to execute the spec.
    """

    schema: type[T]
    sources: Sequence[Source]
    profile: str | None = None
    plugins: Plugins = ()

    def __post_init__(self) -> None:
        """Validate schema, sources, profile, and plugins, storing collections as immutable tuples."""
        require_schema_type(
            self.schema,
            caller="ResolutionSpec()",
            schemaless_hint=_SPEC_SCHEMALESS_HINT,
        )
        _require_profile(self.profile)
        object.__setattr__(self, "sources", require_source_sequence(self.sources))
        object.__setattr__(self, "plugins", _coerce_plugins(self.plugins))

    def with_sources(self, *extra_sources: Source) -> ResolutionSpec[T]:
        """Return a new spec with *extra_sources* appended at highest precedence (ADR 0059)."""
        if not extra_sources:
            return self
        return replace(self, sources=(*self.sources, *extra_sources))

    def with_overrides(self, overrides: Mapping[str, Any]) -> ResolutionSpec[T]:
        """Return a new spec with a highest-precedence MemorySource of *overrides* appended (ADR 0028, 0060, 0064).

        Accepts nested dicts (``{"db": {"host": "x"}}``) or top-level dotted keys
        (``{"db.host": "x"}``). Keys inside nested dicts are preserved verbatim.
        """
        override_source: MemorySource = MemorySource(
            expand_dotted_overrides(overrides),
            name=_OVERRIDES_SOURCE_NAME,
        )
        return self.with_sources(override_source)

    def load(self) -> T:
        """Resolve this spec synchronously and return the validated config (ADR 0061).

        Raises AsyncRequiredError if any participating source is async-only; propagates
        MissingConfigError and ConfigValidationError on validation failure.
        """
        sync_sources: tuple[SyncCapableSource, ...] = require_sync_sources(
            self.sources,
            profile=self.profile,
            alternative="spec.load_async()",
        )
        return resolve(
            self.schema,
            sync_sources,
            profile=self.profile,
            plugins=self.plugins,
        )

    async def load_async(self) -> T:
        """Resolve this spec asynchronously and return the validated config (ADR 0061).

        Gathers AsyncSources concurrently on the running loop and executes sync sources inline.
        """
        return await resolve_async(
            self.schema,
            self.sources,
            profile=self.profile,
            plugins=self.plugins,
        )

    def explain(self) -> Explanation[T]:
        """Resolve this spec synchronously and return a frozen Explanation[T] (ADR 0056, 0061).

        Raises AsyncRequiredError if any participating source is async-only; propagates
        MissingConfigError and ConfigValidationError on validation failure.
        """
        sync_sources: tuple[SyncCapableSource, ...] = require_sync_sources(
            self.sources,
            profile=self.profile,
            alternative="spec.explain_async()",
        )
        return resolve_with_explanation(
            self.schema,
            sync_sources,
            profile=self.profile,
            plugins=self.plugins,
        )

    async def explain_async(self) -> Explanation[T]:
        """Resolve this spec asynchronously and return a frozen Explanation[T] (ADR 0056, 0061)."""
        return await resolve_with_explanation_async(
            self.schema,
            self.sources,
            profile=self.profile,
            plugins=self.plugins,
        )

    @staticmethod
    def schemaless(
        sources: Sequence[Source],
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> ResolutionSpec[SchemalessConfig]:
        """Build a schemaless spec typed as ResolutionSpec[SchemalessConfig] (ADR 0062)."""
        return ResolutionSpec(SchemalessConfig, sources, profile, plugins)


def require_resolution_spec(spec: object, *, caller: str) -> None:
    """Raise TypeError if *spec* is not a ResolutionSpec instance."""
    if not isinstance(spec, ResolutionSpec):
        actual: str = f"class {spec.__name__}" if isinstance(spec, type) else type(spec).__name__
        raise TypeError(f"{caller} expected a ResolutionSpec, got {actual}.")


def require_schema_type(schema: object, *, caller: str, schemaless_hint: str | None = None) -> None:
    """Raise TypeError if *schema* is not a type, optionally appending *schemaless_hint* for None."""
    if schema is None:
        if schemaless_hint is not None:
            raise TypeError(f"{caller} expected a schema type, got None; {schemaless_hint}.")
        raise TypeError(f"{caller} expected a schema type, got None.")
    if not isinstance(schema, type):
        raise TypeError(f"{caller} expected a schema type, got {type(schema).__name__}.")


def _require_profile(profile: object) -> None:
    """Raise TypeError if *profile* is neither None nor a str."""
    if profile is not None and not isinstance(profile, str):
        raise TypeError(f"expected profile to be str or None, got {type(profile).__name__}.")


def _coerce_plugins(plugins: object) -> tuple[object, ...]:
    """Verify *plugins* is a non-string iterable and return it as an immutable tuple."""
    if isinstance(plugins, (str, bytes)) or not isinstance(plugins, Iterable):
        raise TypeError(f"expected a sequence of plugins, got {type(plugins).__name__}.")
    return tuple(plugins)


def load(
    schema: type[T],
    sources: Sequence[SyncCapableSource],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T:
    """Resolve configuration synchronously from *schema* and ordered *sources*.

    *sources* merge from **lowest to highest precedence** (later entries win). Pass
    ``SchemalessConfig`` as *schema* for untyped resolution. Raises TypeError for a
    non-type *schema* or invalid *sources*, *profile*, or *plugins*, and AsyncRequiredError if
    any participating source is async-only; propagates MissingConfigError and
    ConfigValidationError on validation failure. For a prebuilt ResolutionSpec, call
    ``spec.load()``.
    """
    require_schema_type(schema, caller="load()", schemaless_hint=_ENTRY_SCHEMALESS_HINT)
    _require_profile(profile)
    sync_sources: tuple[SyncCapableSource, ...] = require_sync_sources(
        sources,
        profile=profile,
        alternative="load_async()",
    )
    return ResolutionSpec(schema, sync_sources, profile, plugins).load()


async def load_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T:
    """Resolve configuration asynchronously from *schema* and ordered *sources*.

    *sources* merge from **lowest to highest precedence** (later entries win). Pass
    ``SchemalessConfig`` as *schema* for untyped resolution. Raises TypeError for a
    non-type *schema* or invalid *sources*, *profile*, or *plugins*. Gathers AsyncSources
    concurrently on the running loop and executes sync sources inline. For a prebuilt
    ResolutionSpec, call ``await spec.load_async()``.
    """
    require_schema_type(schema, caller="load_async()", schemaless_hint=_ENTRY_SCHEMALESS_HINT)
    return await ResolutionSpec(schema, sources, profile, plugins).load_async()


def explain(
    schema: type[T],
    sources: Sequence[SyncCapableSource],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]:
    """Resolve configuration synchronously and return a frozen Explanation[T].

    *sources* merge from **lowest to highest precedence** (later entries win). Pass
    ``SchemalessConfig`` as *schema* for untyped resolution. Raises TypeError for a
    non-type *schema* or invalid *sources*, *profile*, or *plugins*, and AsyncRequiredError if
    any participating source is async-only; propagates MissingConfigError and
    ConfigValidationError on validation failure. For a prebuilt ResolutionSpec, call
    ``spec.explain()``.
    """
    require_schema_type(schema, caller="explain()", schemaless_hint=_ENTRY_SCHEMALESS_HINT)
    _require_profile(profile)
    sync_sources: tuple[SyncCapableSource, ...] = require_sync_sources(
        sources,
        profile=profile,
        alternative="explain_async()",
    )
    return ResolutionSpec(schema, sync_sources, profile, plugins).explain()


async def explain_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]:
    """Resolve configuration asynchronously and return a frozen Explanation[T].

    *sources* merge from **lowest to highest precedence** (later entries win). Pass
    ``SchemalessConfig`` as *schema* for untyped resolution. Raises TypeError for a
    non-type *schema* or invalid *sources*, *profile*, or *plugins*. For a prebuilt
    ResolutionSpec, call ``await spec.explain_async()``.
    """
    require_schema_type(schema, caller="explain_async()", schemaless_hint=_ENTRY_SCHEMALESS_HINT)
    return await ResolutionSpec(schema, sources, profile, plugins).explain_async()
