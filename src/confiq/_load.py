"""Module defining how configuration loading occurs throughout the confiq package."""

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


_SPEC_WITH_SOURCE_NAME = "spec_with"


@dataclass(frozen=True)
class ResolutionSpec(Generic[T]):
    """Immutable bundle of everything needed to resolve a configuration (design.md §7.1).

    ``sources`` is accepted as any Sequence and stored immutably as a tuple (coerced in
    ``__post_init__``) so the frozen spec cannot be mutated through a shared list.
    """

    schema: type[T] | None
    sources: Sequence[Source]
    profile: str | None = None
    plugins: Plugins = ()

    def __post_init__(self) -> None:
        """Store sources as a tuple so a frozen spec cannot be mutated through a shared list."""
        object.__setattr__(self, "sources", tuple(self.sources))

    def with_sources(self, *extra_sources: Source) -> ResolutionSpec[T]:
        """Return a new spec with *extra_sources* appended at highest precedence (ADR 0059)."""
        if not extra_sources:
            return self
        return replace(self, sources=(*self.sources, *extra_sources))

    @classmethod
    def schemaless(
        cls,
        sources: Sequence[Source],
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> ResolutionSpec[SchemalessConfig]:
        """Build a schemaless spec with the value type solved as SchemalessConfig.

        A bare ResolutionSpec(None, sources) leaves T unsolved for load(spec); this
        factory pins it.
        """
        return cast(
            "ResolutionSpec[SchemalessConfig]",
            cls(None, sources, profile, plugins),
        )


def spec_with(spec: ResolutionSpec[T], overrides: Mapping[str, Any]) -> ResolutionSpec[T]:
    """Return a new spec with a MemorySource(overrides) appended at highest precedence.

    The "splice one key into an existing source list" operation (design.md §11.2,
    ADR 0028) as explicit data flow.
    """
    return spec.with_sources(MemorySource(overrides, name=_SPEC_WITH_SOURCE_NAME))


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
    """Synchronous load entry point (design.md §7.2).

    Accepts a ResolutionSpec as the sole argument, or the convenience form
    ``(schema, sources, *, profile, plugins)``.  Raises ConfiqError if any source
    is an AsyncSource — use load_async() for mixed lists.  Propagates
    ConfigValidationError / MissingConfigError from resolve() on invalid or missing config.
    """
    spec = spec_from_args(schema, sources, profile, plugins)
    return resolve(
        spec.schema,
        cast("Sequence[SyncCapable]", spec.sources),
        profile=spec.profile,
        plugins=spec.plugins,
    )


def spec_from_args(
    schema: type[T] | ResolutionSpec[T] | None,
    sources: Sequence[Source] | None,
    profile: str | None,
    plugins: Plugins,
) -> ResolutionSpec[T]:
    """Build the ResolutionSpec for either load entry point (design.md §7.1).

    The spec form takes the spec alone; the convenience form requires sources. This is the
    color-agnostic dispatch shared by load() and load_async(); the async-only rejection lives
    in resolve(), not here (ADR 0035 corollary 2).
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
    """Asynchronous load entry point (design.md §7.3).

    Accepts a ResolutionSpec as the sole argument, or the convenience form
    ``(schema, sources, *, profile, plugins)``.  Drives AsyncSources natively
    (gathered on the running loop) and runs sync Sources inline; unlike load(),
    async-only sources are accepted rather than rejected.  Propagates
    ConfigValidationError / MissingConfigError from resolve_async() on invalid or missing config.
    """
    spec = spec_from_args(schema, sources, profile, plugins)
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
    """Synchronous resolution observability entry point (design.md §7.5, ADR 0056).

    Mirrors load() and returns a frozen Explanation[T] pairing the validated value with
    per-leaf origin, shadowed override trail, and automatic Secret* masking.
    """
    spec = spec_from_args(schema, sources, profile, plugins)
    return resolve_with_explanation(
        spec.schema,
        cast("Sequence[SyncCapable]", spec.sources),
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
    """Asynchronous resolution observability entry point (design.md §7.5, ADR 0056).

    Mirrors load_async() and returns a frozen Explanation[T] pairing the validated value with
    per-leaf origin, shadowed override trail, and automatic Secret* masking.
    """
    spec = spec_from_args(schema, sources, profile, plugins)
    return await resolve_with_explanation_async(
        spec.schema,
        spec.sources,
        profile=spec.profile,
        plugins=spec.plugins,
    )
