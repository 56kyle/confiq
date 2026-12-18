"""Module defining LazyConfig, the opt-in lazy proxy for ambient config access."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import NoReturn
from typing import cast
from typing import overload

from pydantic import TypeAdapter
from pydantic import ValidationError
from typing_extensions import override

from confiq._hookspecs import make_plugin_manager
from confiq._hookspecs import resolve_schema_adapter
from confiq._load import ResolutionSpec
from confiq._load import load
from confiq._load import spec_from_args
from confiq._merge import FetchedEntry
from confiq._merge import merge_sources
from confiq._resolve import error_may_expose_secret
from confiq._types import Plugins
from confiq._types import T
from confiq.adapter._kinds import is_typed_dict
from confiq.adapter._path_table import secret_paths
from confiq.context import current_override
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ErrorContext
from confiq.exceptions import SchemaError
from confiq.exceptions import join_loc


if TYPE_CHECKING:
    from collections.abc import Generator
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq.adapter._schema_adapter import SchemaAdapter
    from confiq.source._source import SyncCapable


_NOT_BOUND_MESSAGE = "LazyConfig is not bound: call bind() before dereferencing config."
_UNSUPPORTED_SCHEMA_MESSAGE = (
    "LazyConfig requires a Pydantic model or dataclass schema; "
    "schemaless and TypedDict configs use subscript access rather than attribute forwarding."
)
_BASE_SOURCE_NAME = "base"
_OVERRIDE_SOURCE_NAME = "override"


class _UnboundConfigError(AttributeError):
    """Raised on dereference of an unbound LazyConfig proxy (design.md §8.4).

    Subclasses AttributeError so that hasattr()/getattr()-with-default probes on an
    unbound proxy degrade normally, while a direct value read still raises loudly.
    """


@dataclass(frozen=True)
class _BoundState(Generic[T]):
    """All state established atomically by LazyConfig binding and cleared together by reset()."""

    base: T
    adapter: SchemaAdapter[Any]
    secrets: frozenset[str]
    base_mapping: dict[str, Any]
    override_cache: dict[int, tuple[Mapping[str, Any], T]] = field(default_factory=dict)

    def snapshot_for(self, overlay: Mapping[str, Any]) -> T:
        """Return the validated base+overlay snapshot, memoised per overlay identity (ADR 0031)."""
        key = id(overlay)
        cached = self.override_cache.get(key)
        if cached is not None and cached[0] is overlay:
            return cached[1]
        snapshot = self._validate_overlay(overlay)
        self.override_cache[key] = (overlay, snapshot)
        return snapshot

    def _validate_overlay(self, overlay: Mapping[str, Any]) -> T:
        """Merge *overlay* over the base mapping at highest precedence and validate (ADR 0031)."""
        merged = merge_sources(
            [
                FetchedEntry(_BASE_SOURCE_NAME, self.base_mapping),
                FetchedEntry(_OVERRIDE_SOURCE_NAME, dict(overlay)),
            ],
        ).merged
        try:
            return cast("T", self.adapter.validate(merged))
        except ValidationError as error:
            contexts = tuple(
                ErrorContext(field_path=join_loc(detail["loc"]), sources=(_OVERRIDE_SOURCE_NAME,))
                for detail in error.errors()
            )
            if any(error_may_expose_secret(context.field_path, self.secrets) for context in contexts):
                raise ConfigValidationError(contexts, original=None) from None
            raise ConfigValidationError(contexts, original=error) from error


class LazyConfig(Generic[T]):
    """Opt-in lazy proxy for ambient config access (design.md §8.4, ADR 0019, 0059).

    Usage::

        # myapp/config.py
        config_handle = LazyConfig(
            Settings,
            sources=[FileSource("config.toml", required=False), EnvSource("MYAPP")],
        )
        config = config_handle.value   # typed as Settings; import this everywhere

        # myapp/__main__.py
        config_handle.bind(TyperSource())

        # tests
        with config_handle.bound_to(Settings(...)):
            ...

    ``value`` is a stable proxy object: it forwards every attribute to the
    wrapped config value, checking context.current_override() first so scoped
    data overlays flow through transparently.

    Lifecycle controls live on the handle, not the proxy, to avoid shadowing
    schema fields of the same names.
    """

    @overload
    def __init__(self, spec: ResolutionSpec[T], /) -> None: ...
    @overload
    def __init__(
        self,
        schema: type[T],
        sources: Sequence[SyncCapable],
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> None: ...
    def __init__(
        self,
        schema: type[T] | ResolutionSpec[T],
        sources: Sequence[SyncCapable] | None = None,
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> None:
        spec = spec_from_args(schema, sources, profile, plugins)
        self._schema: type[T] = _require_attribute_schema(spec.schema)
        self._spec: ResolutionSpec[T] = spec
        self._state: _BoundState[T] | None = None
        self._proxy: _LazyProxy[T] = _LazyProxy(self)

    @property
    def value(self) -> T:
        """The lazy proxy, typed as the schema.

        Never raises: the "not bound" error surfaces on proxy dereference, so
        ``config = handle.value`` at import time is always safe.
        """
        return cast("T", self._proxy)

    def bind(self, *extra_sources: SyncCapable) -> None:
        """Resolve and bind the base config from the configured spec plus any *extra_sources* (ADR 0059).

        Any *extra_sources* (such as ``TyperSource()`` or ``ClickSource()``) are appended at
        highest precedence. All resolution runs before state assignment, so a failed bind
        leaves prior state intact.
        """
        self.bind_spec(self._spec.with_sources(*extra_sources))

    def bind_spec(self, spec: ResolutionSpec[T]) -> None:
        """Resolve and bind the handle from an explicit *spec* (ADR 0059).

        Useful when a caller needs dynamic source ordering or a test-only spec. Refuses
        specs whose schema is unsupported or does not match the handle's configured schema.
        All resolution runs before state assignment, so a failed bind leaves prior state intact.
        """
        schema = _require_matching_schema(spec.schema, self._schema)
        base = load(spec)
        self._state = _build_bound_state(base, schema, spec.plugins)

    def bind_value(self, value: T) -> None:
        """Bind the handle directly to an already-constructed config *value* with no I/O (ADR 0059).

        Uses the configured schema and plugins so context.override() overlays continue to
        merge, validate, and redact secrets identically to a loaded base.
        """
        if not isinstance(value, self._schema):
            raise TypeError(
                f"LazyConfig expected a {self._schema.__name__} instance, got {type(value).__name__}.",
            )
        self._state = _build_bound_state(value, self._schema, self._spec.plugins)

    @contextmanager
    def bound_to(self, target: T | ResolutionSpec[T]) -> Generator[None, None, None]:
        """Bind to *target* (a config value or ResolutionSpec) for the block, then restore prior state (ADR 0059)."""
        previous = self._state
        if isinstance(target, ResolutionSpec):
            self.bind_spec(cast("ResolutionSpec[T]", target))
        else:
            self.bind_value(target)
        try:
            yield
        finally:
            self._state = previous

    def reset(self) -> None:
        """Clear the bound state, returning the proxy to unbound."""
        self._state = None

    @property
    def bound(self) -> bool:
        """True when bound and before reset() clears the state."""
        return self._state is not None

    def _resolve_active_target(self) -> T:
        """Return the active base or override-overlaid snapshot, or refuse if unbound."""
        state = self._state
        if state is None:
            raise _UnboundConfigError(_NOT_BOUND_MESSAGE)
        active_override = current_override()
        return state.base if active_override is None else state.snapshot_for(active_override)

    def _peek_base(self) -> T | None:
        """Return the bound base or None, never raising (for __class__/__repr__ support)."""
        return None if self._state is None else self._state.base


def _require_attribute_schema(schema: type[T] | None) -> type[T]:
    """Refuse schemaless and TypedDict schemas on LazyConfig, whose proxy forwards attribute access."""
    if schema is None or is_typed_dict(schema):
        raise SchemaError(_UNSUPPORTED_SCHEMA_MESSAGE)
    return schema


def _require_matching_schema(spec_schema: type[T] | None, expected: type[T]) -> type[T]:
    """Ensure *spec_schema* is supported and matches the LazyConfig handle's configured schema."""
    validated = _require_attribute_schema(spec_schema)
    if validated is not expected:
        raise SchemaError(
            f"LazyConfig expected a ResolutionSpec for {expected.__name__}, got {validated.__name__}.",
        )
    return validated


def _build_bound_state(base: T, schema: type[T], plugins: Plugins) -> _BoundState[T]:
    """Build an immutable _BoundState pairing *base* with its adapter, secrets, and mapping form."""
    manager = make_plugin_manager(plugins)
    adapter = resolve_schema_adapter(manager, schema)
    dumped = cast("object", TypeAdapter(schema).dump_python(base))
    if not isinstance(dumped, dict):
        raise TypeError(
            f"LazyConfig expected a mapping-serializable {schema.__name__} instance, got {type(base).__name__}.",
        )
    return _BoundState(
        base=base,
        adapter=adapter,
        secrets=secret_paths(schema),
        base_mapping=cast("dict[str, Any]", dumped),
    )


class _LazyProxy(Generic[T]):
    """Internal proxy object returned by LazyConfig.value.

    Forwards every attribute access to the wrapped config value after checking
    context.current_override(). isinstance() works via __class__ forwarding.
    The same proxy instance is returned on every LazyConfig.value access so
    ``from myapp.config import config`` stays a stable reference.
    """

    def __init__(self, handle: LazyConfig[T]) -> None:
        self._handle: LazyConfig[T] = handle

    @override
    def __setattr__(self, name: str, value: object) -> None:
        if name == "_handle":
            super().__setattr__(name, value)
            return
        raise AttributeError("the config proxy is read-only; it forwards reads to the bound config value")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __copy__(self) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __getattr__(self, name: str) -> Any:  # pyright: ignore[reportAny]  # transparent proxy: forwards to the Any-typed wrapped value
        target = self._handle._resolve_active_target()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        return getattr(target, name)  # pyright: ignore[reportAny]  # transparent proxy: wrapped value is Any-typed

    @property
    def __class__(self) -> type:  # pyright: ignore[reportIncompatibleMethodOverride]  # transparent proxy: isinstance forwards to the wrapped type
        """Forward isinstance() checks to the wrapped value's class."""
        base = self._handle._peek_base()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        return type(base) if base is not None else _LazyProxy

    @override
    def __repr__(self) -> str:
        base = self._handle._peek_base()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        if base is None:
            return "<LazyConfig value: unbound>"
        return f"<LazyConfig value: bound to {type(base).__name__}>"
