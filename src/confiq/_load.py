"""Public configuration loading, spec composition, and explanation entry points."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import cast
from typing import overload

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


@dataclass(frozen=True)
class ResolutionSpec(Generic[T]):
    """Immutable bundle of schema, sources, profile, and plugins for resolution (design.md §7.1, ADR 0061).

    Coerces ``sources`` and ``plugins`` to tuples in ``__post_init__`` so external list
    mutations cannot alter a frozen spec. Construct schemaless specs via
    ``ResolutionSpec.schemaless()`` so the return type resolves to ``SchemalessConfig``.
    Call ``load()``, ``load_async()``, ``explain()``, or ``explain_async()`` to execute
    the spec, or compose new specs with ``with_sources()`` and ``with_overrides()``.
    """

    schema: type[T] | None
    sources: Sequence[Source]
    profile: str | None = None
    plugins: Plugins = ()

    def __post_init__(self) -> None:
        """Store sources and plugins as immutable tuples."""
        object.__setattr__(self, "sources", tuple(self.sources))
        object.__setattr__(self, "plugins", tuple(self.plugins))

    def with_sources(self, *extra_sources: Source) -> ResolutionSpec[T]:
        """Return a new spec with *extra_sources* appended at highest precedence (ADR 0059)."""
        if not extra_sources:
            return self
        return replace(self, sources=(*self.sources, *extra_sources))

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
        # ResolutionSpec.schemaless() pairs schema=None with T=SchemalessConfig.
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
        # ResolutionSpec.schemaless() pairs schema=None with T=SchemalessConfig.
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
        """Resolve this spec synchronously and return a frozen Explanation[T] (ADR 0056, 0061)."""
        sync_sources: tuple[SyncCapable, ...] = require_sync_sources(
            self.sources,
            alternative="spec.explain_async()",
        )
        # ResolutionSpec.schemaless() pairs schema=None with T=SchemalessConfig.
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
        # ResolutionSpec.schemaless() pairs schema=None with T=SchemalessConfig.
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
            cls(None, sources, profile, plugins),
        )


def require_resolution_spec(spec: object, *, caller: str) -> None:
    """Raise TypeError if *spec* is not a ResolutionSpec instance."""
    if not isinstance(spec, ResolutionSpec):
        actual: str = f"class {spec.__name__}" if isinstance(spec, type) else type(spec).__name__
        raise TypeError(f"{caller} expected a ResolutionSpec, got {actual}.")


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

    For a prebuilt ResolutionSpec, call ``spec.explain()``.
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
