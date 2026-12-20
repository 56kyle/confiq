"""Public configuration loading, spec composition, and explanation entry points."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import cast
from typing import overload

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
    """Immutable bundle of schema, sources, profile, and plugins for resolution (design.md §7.1).

    Coerces ``sources`` to a tuple in ``__post_init__`` so external list mutations cannot
    alter a frozen spec.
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


@overload
def load(spec: ResolutionSpec[T], /) -> T: ...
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
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[SyncCapable] | None = None,
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Resolve configuration synchronously from a ResolutionSpec or ``(schema, sources, *, profile, plugins)``.

    Raises ConfiqError if any source is async-only; propagates MissingConfigError and
    ConfigValidationError on validation failure.
    """
    spec: ResolutionSpec[T] = spec_from_args(schema, sources, profile, plugins)
    return resolve(
        spec.schema,
        spec.sources,
        profile=spec.profile,
        plugins=spec.plugins,
    )


def spec_from_args(
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[Source] | None,
    profile: str | None,
    plugins: Plugins,
) -> ResolutionSpec[T]:
    """Normalize spec-form or convenience-form arguments into a ResolutionSpec.

    Shared by load(), load_async(), explain(), explain_async(), and LazyConfig.__init__.
    Raises TypeError when extra arguments accompany a ResolutionSpec or when sources is omitted.
    """
    if isinstance(schema, ResolutionSpec):
        if sources is not None or profile is not None or plugins != ():
            raise TypeError(
                "the spec form takes the spec alone; pass sources/profile/plugins through "
                + "the ResolutionSpec, or use the convenience form (schema, sources, ...).",
            )
        return schema
    if sources is None:
        raise TypeError("the convenience form requires sources.")
    return ResolutionSpec(schema, sources, profile, plugins)


@overload
async def load_async(spec: ResolutionSpec[T], /) -> T: ...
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
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[Source] | None = None,
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> T | SchemalessConfig:
    """Resolve configuration asynchronously from a ResolutionSpec or ``(schema, sources, *, profile, plugins)``.

    Gathers AsyncSources concurrently on the running loop and executes sync sources inline.
    """
    spec: ResolutionSpec[T] = spec_from_args(schema, sources, profile, plugins)
    return await resolve_async(
        spec.schema,
        spec.sources,
        profile=spec.profile,
        plugins=spec.plugins,
    )


@overload
def explain(spec: ResolutionSpec[T], /) -> Explanation[T]: ...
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
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[SyncCapable] | None = None,
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T | SchemalessConfig]:
    """Resolve configuration synchronously and return a frozen Explanation[T] with provenance (ADR 0056)."""
    spec: ResolutionSpec[T] = spec_from_args(schema, sources, profile, plugins)
    return resolve_with_explanation(
        spec.schema,
        spec.sources,
        profile=spec.profile,
        plugins=spec.plugins,
    )


@overload
async def explain_async(spec: ResolutionSpec[T], /) -> Explanation[T]: ...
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
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[Source] | None = None,
    *,
    profile: str | None = None,
    plugins: Plugins = (),
) -> Explanation[T | SchemalessConfig]:
    """Resolve configuration asynchronously and return a frozen Explanation[T] with provenance (ADR 0056)."""
    spec: ResolutionSpec[T] = spec_from_args(schema, sources, profile, plugins)
    return await resolve_with_explanation_async(
        spec.schema,
        spec.sources,
        profile=spec.profile,
        plugins=spec.plugins,
    )
