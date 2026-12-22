"""Public configuration loading, spec composition, and explanation entry points."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import cast
from typing import overload

from confiq._resolve import require_source_sequence
from confiq._resolve import require_sync_sources
from confiq._resolve import resolve
from confiq._resolve import resolve_async
from confiq._resolve import resolve_with_explanation
from confiq._resolve import resolve_with_explanation_async
from confiq._types import Plugins
from confiq._types import T
from confiq.source._memory import MemorySource


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq._explain import Explanation
    from confiq._schemaless import SchemalessConfig
    from confiq.source._source import Source
    from confiq.source._source import SyncCapable


_OVERRIDES_SOURCE_NAME: str = "overrides"


@dataclass(frozen=True, init=False)
class ResolutionSpec(Generic[T]):
    """Immutable bundle of schema, sources, profile, and plugins for resolution (design.md §7.1, ADR 0061).

    Construct typed specs with ``ResolutionSpec(Schema, sources, ...)`` and schemaless specs
    with ``ResolutionSpec.schemaless(sources, ...)`` so the return type resolves to
    ``SchemalessConfig``. Coerces ``sources`` and ``plugins`` to tuples so external list
    mutations cannot alter a frozen spec.

    Compose new specs with ``with_sources()`` and ``with_overrides()``; do not call
    ``dataclasses.replace()`` on schemaless specs, because ``ResolutionSpec.__init__``
    requires a schema type. Call ``load()``, ``load_async()``, ``explain()``, or
    ``explain_async()`` to execute the spec.
    """

    schema: type[T] | None
    sources: Sequence[Source]
    profile: str | None = None
    plugins: Plugins = ()

    def __init__(
        self,
        schema: type[T],
        sources: Sequence[Source],
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> None:
        """Create a typed ResolutionSpec for *schema* and *sources* (ADR 0061).

        Raises TypeError if *schema* is None (pointing to ResolutionSpec.schemaless()) or
        not a type, or if *sources* is not a sequence of Source instances.
        """
        require_schema_type(
            schema,
            caller="ResolutionSpec()",
            schemaless_hint="use ResolutionSpec.schemaless() for schemaless specs",
        )
        self._assign_fields(schema, sources, profile, plugins)

    def _assign_fields(
        self,
        schema: type[T] | None,
        sources: Sequence[Source],
        profile: str | None,
        plugins: Plugins,
    ) -> None:
        """Validate sources and store all fields on the frozen instance."""
        validated_sources: tuple[Source, ...] = require_source_sequence(sources)
        object.__setattr__(self, "schema", schema)
        object.__setattr__(self, "sources", validated_sources)
        object.__setattr__(self, "profile", profile)
        object.__setattr__(self, "plugins", tuple(plugins))

    @classmethod
    def _from_fields(
        cls,
        schema: type[T] | None,
        sources: Sequence[Source],
        profile: str | None,
        plugins: Plugins,
    ) -> ResolutionSpec[T]:
        """Allocate and populate a spec directly, bypassing __init__'s non-None schema guard."""
        instance: ResolutionSpec[T] = cls.__new__(cls)
        instance._assign_fields(schema, sources, profile, plugins)
        return instance

    def with_sources(self, *extra_sources: Source) -> ResolutionSpec[T]:
        """Return a new spec with *extra_sources* appended at highest precedence (ADR 0059)."""
        if not extra_sources:
            return self
        return self._from_fields(
            self.schema,
            (*self.sources, *extra_sources),
            self.profile,
            self.plugins,
        )

    def with_overrides(self, overrides: Mapping[str, Any]) -> ResolutionSpec[T]:
        """Return a new spec with a highest-precedence MemorySource of *overrides* appended (ADR 0028, 0060)."""
        override_source: MemorySource = MemorySource(overrides, name=_OVERRIDES_SOURCE_NAME)
        return self.with_sources(override_source)

    def load(self) -> T:
        """Resolve this spec synchronously and return the validated config (ADR 0061).

        Raises ConfiqError if any source is async-only; propagates MissingConfigError and
        ConfigValidationError on validation failure.
        """
        sync_sources: tuple[SyncCapable, ...] = require_sync_sources(
            self.sources,
            alternative="spec.load_async()",
        )
        # ResolutionSpec.schemaless() is the sole path that sets schema=None with T=SchemalessConfig.
        return cast(
            "T",
            resolve(
                self.schema,
                sync_sources,
                profile=self.profile,
                plugins=self.plugins,
            ),
        )

    async def load_async(self) -> T:
        """Resolve this spec asynchronously and return the validated config (ADR 0061).

        Gathers AsyncSources concurrently on the running loop and executes sync sources inline.
        """
        # ResolutionSpec.schemaless() is the sole path that sets schema=None with T=SchemalessConfig.
        return cast(
            "T",
            await resolve_async(
                self.schema,
                self.sources,
                profile=self.profile,
                plugins=self.plugins,
            ),
        )

    def explain(self) -> Explanation[T]:
        """Resolve this spec synchronously and return a frozen Explanation[T] (ADR 0056, 0061).

        Raises ConfiqError if any source is async-only; propagates MissingConfigError and
        ConfigValidationError on validation failure.
        """
        sync_sources: tuple[SyncCapable, ...] = require_sync_sources(
            self.sources,
            alternative="spec.explain_async()",
        )
        # ResolutionSpec.schemaless() is the sole path that sets schema=None with T=SchemalessConfig.
        return cast(
            "Explanation[T]",
            resolve_with_explanation(
                self.schema,
                sync_sources,
                profile=self.profile,
                plugins=self.plugins,
            ),
        )

    async def explain_async(self) -> Explanation[T]:
        """Resolve this spec asynchronously and return a frozen Explanation[T] (ADR 0056, 0061)."""
        # ResolutionSpec.schemaless() is the sole path that sets schema=None with T=SchemalessConfig.
        return cast(
            "Explanation[T]",
            await resolve_with_explanation_async(
                self.schema,
                self.sources,
                profile=self.profile,
                plugins=self.plugins,
            ),
        )

    @classmethod
    def schemaless(
        cls,
        sources: Sequence[Source],
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> ResolutionSpec[SchemalessConfig]:
        """Build a schemaless spec typed as ResolutionSpec[SchemalessConfig]."""
        return cast(
            "ResolutionSpec[SchemalessConfig]",
            cls._from_fields(None, sources, profile, plugins),
        )


def require_resolution_spec(spec: object, *, caller: str) -> None:
    """Raise TypeError if *spec* is not a ResolutionSpec instance."""
    if not isinstance(spec, ResolutionSpec):
        actual: str = f"class {spec.__name__}" if isinstance(spec, type) else type(spec).__name__
        raise TypeError(f"{caller} expected a ResolutionSpec, got {actual}.")


def require_schema_type(schema: object, *, caller: str, schemaless_hint: str | None = None) -> None:
    """Raise TypeError if *schema* is not a type, optionally guiding None callers to a schemaless factory."""
    if schema is None and schemaless_hint is not None:
        raise TypeError(f"{caller} expected a schema type, got None; {schemaless_hint}.")
    if not isinstance(schema, type):
        raise TypeError(f"{caller} expected a schema type, got {type(schema).__name__}.")


def _build_spec(
    schema: type[T] | None,
    sources: Sequence[Source],
    profile: str | None,
    plugins: Plugins,
) -> ResolutionSpec[T] | ResolutionSpec[SchemalessConfig]:
    """Build a typed or schemaless ResolutionSpec preserving the schema/T pairing invariant."""
    if schema is None:
        return ResolutionSpec.schemaless(sources, profile=profile, plugins=plugins)
    return ResolutionSpec(schema, sources, profile=profile, plugins=plugins)


@overload
def load(
    schema: type[T],
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T: ...
@overload
def load(
    schema: None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> SchemalessConfig: ...
def load(
    schema: type[T] | None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Resolve configuration synchronously from *schema* and *sources* (design.md §7.2, ADR 0061).

    Raises ConfiqError if any source is async-only; propagates MissingConfigError and
    ConfigValidationError on validation failure. For a prebuilt ResolutionSpec, call
    ``spec.load()``.
    """
    sync_sources: tuple[SyncCapable, ...] = require_sync_sources(
        sources,
        alternative="load_async()",
    )
    spec: ResolutionSpec[T] | ResolutionSpec[SchemalessConfig] = _build_spec(
        schema,
        sync_sources,
        profile,
        plugins,
    )
    return spec.load()


@overload
async def load_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T: ...
@overload
async def load_async(
    schema: None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> SchemalessConfig: ...
async def load_async(
    schema: type[T] | None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Resolve configuration asynchronously from *schema* and *sources* (design.md §7.3, ADR 0061).

    Gathers AsyncSources concurrently on the running loop and executes sync sources inline.
    For a prebuilt ResolutionSpec, call ``await spec.load_async()``.
    """
    spec: ResolutionSpec[T] | ResolutionSpec[SchemalessConfig] = _build_spec(
        schema,
        sources,
        profile,
        plugins,
    )
    return await spec.load_async()


@overload
def explain(
    schema: type[T],
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]: ...
@overload
def explain(
    schema: None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[SchemalessConfig]: ...
def explain(
    schema: type[T] | None,
    sources: Sequence[SyncCapable],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T] | Explanation[SchemalessConfig]:
    """Resolve configuration synchronously and return a frozen Explanation[T] (ADR 0056, 0061).

    Raises ConfiqError if any source is async-only; propagates MissingConfigError and
    ConfigValidationError on validation failure. For a prebuilt ResolutionSpec, call
    ``spec.explain()``.
    """
    sync_sources: tuple[SyncCapable, ...] = require_sync_sources(
        sources,
        alternative="explain_async()",
    )
    spec: ResolutionSpec[T] | ResolutionSpec[SchemalessConfig] = _build_spec(
        schema,
        sync_sources,
        profile,
        plugins,
    )
    return spec.explain()


@overload
async def explain_async(
    schema: type[T],
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T]: ...
@overload
async def explain_async(
    schema: None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[SchemalessConfig]: ...
async def explain_async(
    schema: type[T] | None,
    sources: Sequence[Source],
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T] | Explanation[SchemalessConfig]:
    """Resolve configuration asynchronously and return a frozen Explanation[T] (ADR 0056, 0061).

    For a prebuilt ResolutionSpec, call ``await spec.explain_async()``.
    """
    spec: ResolutionSpec[T] | ResolutionSpec[SchemalessConfig] = _build_spec(
        schema,
        sources,
        profile,
        plugins,
    )
    return await spec.explain_async()
