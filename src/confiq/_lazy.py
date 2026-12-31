"""Opt-in lazy proxy (LazyConfig) for ambient configuration access (design.md §8.4)."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from contextlib import AbstractContextManager
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import NoReturn
from typing import TypeVar
from typing import cast
from weakref import WeakKeyDictionary

from pydantic import PydanticSchemaGenerationError
from pydantic import TypeAdapter
from pydantic import ValidationError
from typing_extensions import override

from confiq._hookspecs import make_plugin_manager
from confiq._hookspecs import resolve_schema_adapter
from confiq._load import ResolutionSpec
from confiq._load import require_resolution_spec
from confiq._load import require_schema_type
from confiq._merge import FetchedEntry
from confiq._merge import merge_sources
from confiq._paths import copy_str_keyed_mapping
from confiq._paths import expand_dotted_overrides
from confiq._resolve import error_may_expose_secret
from confiq._resolve import parse_configured_fields
from confiq._resolve import safe_validation_message
from confiq._resolve import select_sync_sources
from confiq._schemaless import SchemalessConfig
from confiq._types import Plugins
from confiq._types import T
from confiq.adapter._kinds import is_typed_dict
from confiq.adapter._path_table import secret_paths
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ErrorContext
from confiq.exceptions import SchemaError
from confiq.exceptions import UnboundConfigError
from confiq.exceptions import join_error_location


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Generator
    from collections.abc import Mapping
    from collections.abc import Sequence
    from contextvars import Token
    from types import TracebackType

    import pluggy

    from confiq._merge import ResolvedSnapshot
    from confiq._types import FieldAnnotations
    from confiq.adapter._schema_adapter import SchemaAdapter
    from confiq.source._source import SyncCapableSource


_SchemaT = TypeVar("_SchemaT")
_NOT_BOUND_MESSAGE: str = (
    "LazyConfig is not bound: call bind(), bind_value(), or bound_to() before dereferencing config."
)
_REENTRANT_OVERRIDE_MESSAGE: str = "LazyConfig.override() context manager is not re-entrant."
_UNSUPPORTED_SCHEMA_MESSAGE: str = (
    "LazyConfig requires a Pydantic model or dataclass schema; "
    "schemaless and TypedDict configs use subscript access rather than attribute forwarding."
)
_BASE_SOURCE_NAME: str = "base"
_OUTER_OVERRIDE_SOURCE_NAME: str = "outer-override"
_OVERRIDE_SOURCE_NAME: str = "override"
_PROXY_INTERNAL_ATTRIBUTES: frozenset[str] = frozenset({"_resolve_target", "_peek_base"})


@dataclass(frozen=True, eq=False)
class _OverrideFrame:
    """Weak-referenceable, identity-hashed frame holding a copied scoped override mapping."""

    data: Mapping[str, Any]


class OverrideScope(AbstractContextManager[None], AbstractAsyncContextManager[None]):
    """Sync and async context manager applying a stacked override frame to one LazyConfig (ADR 0063, 0066)."""

    def __init__(
        self,
        override_var: ContextVar[_OverrideFrame | None],
        incoming: Mapping[str, Any],
        validate_if_bound: Callable[[_OverrideFrame], None],
    ) -> None:
        self._override_var: ContextVar[_OverrideFrame | None] = override_var
        self._incoming: dict[str, Any] = deepcopy(expand_dotted_overrides(incoming))
        self._validate_if_bound: Callable[[_OverrideFrame], None] = validate_if_bound
        self._token: Token[_OverrideFrame | None] | None = None

    @override
    def __enter__(self) -> None:
        if self._token is not None:
            raise RuntimeError(_REENTRANT_OVERRIDE_MESSAGE)
        _ = super().__enter__()
        outer: _OverrideFrame | None = self._override_var.get()
        merged_data: Mapping[str, Any]
        if outer is None:
            merged_data = self._incoming
        else:
            merged_data = merge_sources(
                [
                    FetchedEntry(_OUTER_OVERRIDE_SOURCE_NAME, outer.data),
                    FetchedEntry(_OVERRIDE_SOURCE_NAME, self._incoming),
                ],
            ).merged
        frame: _OverrideFrame = _OverrideFrame(data=merged_data)
        self._validate_if_bound(frame)
        self._token = self._override_var.set(frame)

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._token is not None:
            self._override_var.reset(self._token)
            self._token = None

    @override
    async def __aenter__(self) -> None:
        self.__enter__()

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.__exit__(exc_type, exc_value, traceback)


@dataclass(frozen=True)
class _BoundState(Generic[T]):
    """Bound config state swapped atomically by bind/reset, with a weak per-override memo cache."""

    base: T
    adapter: SchemaAdapter[T]
    metadata: FieldAnnotations
    secrets: frozenset[str]
    base_mapping: dict[str, Any]
    override_cache: WeakKeyDictionary[_OverrideFrame, T] = field(default_factory=WeakKeyDictionary)

    def snapshot_for(self, frame: _OverrideFrame) -> T:
        """Return the validated base-plus-overlay snapshot, memoized per active override frame (ADR 0031)."""
        cached: T | None = self.override_cache.get(frame)
        if cached is not None:
            return cached
        snapshot: T = self._validate_overlay(frame.data)
        self.override_cache[frame] = snapshot
        return snapshot

    def _validate_overlay(self, overlay: Mapping[str, Any]) -> T:
        """Merge *overlay* over the base mapping, coerce overridden leaves, and validate (ADR 0031)."""
        snapshot: ResolvedSnapshot = merge_sources(
            [
                FetchedEntry(_BASE_SOURCE_NAME, self.base_mapping),
                FetchedEntry(_OVERRIDE_SOURCE_NAME, dict(overlay)),
            ],
        )
        coerced: Mapping[str, Any] = parse_configured_fields(
            snapshot.merged,
            self.metadata,
            snapshot.provenance,
            self.secrets,
            only_source=_OVERRIDE_SOURCE_NAME,
        )
        try:
            return self.adapter.validate(coerced)
        except ValidationError as error:
            contexts: list[ErrorContext] = []
            for detail in error.errors():
                field_path: str = join_error_location(detail["loc"])
                contexts.append(
                    ErrorContext(
                        field_path=field_path,
                        sources=(_OVERRIDE_SOURCE_NAME,),
                        message=safe_validation_message(detail, field_path, self.secrets),
                    ),
                )
            context_tuple: tuple[ErrorContext, ...] = tuple(contexts)
            if any(error_may_expose_secret(context.field_path, self.secrets) for context in context_tuple):
                raise ConfigValidationError(context_tuple, original=None) from None
            raise ConfigValidationError(context_tuple, original=error) from error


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
            with config_handle.override({"database.host": "test-db"}):
                ...

    ``value`` is a stable proxy object: it forwards every attribute to the
    wrapped config value, checking any active ``config_handle.override()`` scope
    first so scoped data overlays flow through transparently.

    Lifecycle controls live on the handle, not the proxy, to avoid shadowing
    schema fields of the same names. ``LazyConfig`` does not auto-load on first
    attribute access; call ``bind()``, ``bind_value()``, or ``bound_to()`` before
    reading ``value``.
    """

    def __init__(
        self,
        schema: type[T],
        sources: Sequence[SyncCapableSource] = (),
        *,
        profile: str | None = None,
        plugins: Plugins = (),
    ) -> None:
        """Create an unbound LazyConfig from *schema* and optional *sources* (ADR 0059, 0061).

        *sources* defaults to ``()`` for applications that bind exclusively via
        ``bind_spec()`` or ``bound_to()``. Refuses non-type schemas upfront with TypeError
        and schemaless or TypedDict schemas with SchemaError. For a prebuilt ResolutionSpec,
        call ``LazyConfig.from_spec(spec)``.
        """
        _require_attribute_schema(schema)
        self._init_from_spec(ResolutionSpec(schema, sources, profile, plugins))

    @classmethod
    def from_spec(cls: type[LazyConfig[Any]], spec: ResolutionSpec[_SchemaT]) -> LazyConfig[_SchemaT]:
        """Create an unbound LazyConfig from a prebuilt *spec* (ADR 0059, 0061).

        Refuses non-ResolutionSpec inputs with TypeError and schemaless or TypedDict
        specs upfront with SchemaError.
        """
        require_resolution_spec(spec, caller="LazyConfig.from_spec()")
        _require_attribute_schema(spec.schema)
        instance: LazyConfig[_SchemaT] = cls.__new__(cls)
        instance._init_from_spec(spec)
        return instance

    def _init_from_spec(self, spec: ResolutionSpec[T]) -> None:
        """Initialize handle state identically for both __init__ and from_spec."""
        self._spec: ResolutionSpec[T] = spec
        self._state: _BoundState[T] | None = None
        self._override_var: ContextVar[_OverrideFrame | None] = ContextVar(
            f"_confiq_override_{id(self)}",
            default=None,
        )
        self._proxy: _LazyProxy[T] = _LazyProxy(self._resolve_active_target, self._peek_base)

    @property
    def value(self) -> T:
        """Return the stable lazy proxy, typed as the schema.

        Never raises: the unbound error surfaces on proxy dereference, so
        ``config = handle.value`` at import time is always safe.
        """
        return cast("T", self._proxy)

    def bind(self, *extra_sources: SyncCapableSource) -> None:
        """Resolve and bind the base config from the configured spec plus any *extra_sources* (ADR 0059).

        Any *extra_sources* (such as ``TyperSource()`` or ``ClickSource()``) are appended at
        highest precedence. All resolution runs before state assignment, so a failed bind
        leaves prior state intact.
        """
        self.bind_spec(self._spec.with_sources(*extra_sources))

    def bind_spec(self, spec: ResolutionSpec[T]) -> None:
        """Resolve and bind the handle from an explicit *spec* (ADR 0059).

        Refuses non-ResolutionSpec inputs with TypeError, specs whose schema is
        unsupported or does not match the handle's configured schema with SchemaError,
        and participating async-only sources with AsyncRequiredError pointing to bind_value(). All resolution
        runs before state assignment, so a failed bind leaves prior state intact.
        """
        require_resolution_spec(spec, caller="LazyConfig.bind_spec()")
        _require_matching_schema(spec.schema, self._spec.schema)
        _ = select_sync_sources(
            spec.sources,
            profile=spec.profile,
            alternative="bind_value(await spec.load_async())",
            action="bound",
        )
        base: T = spec.load()
        self._state = _build_bound_state(base, self._spec.schema, spec.plugins)

    def bind_value(self, value: T) -> None:
        """Bind the handle directly to an already-constructed config *value* with no I/O (ADR 0059).

        Uses the configured schema and plugins so override() overlays continue to
        merge, validate, and redact secrets identically to a loaded base.
        """
        schema: type[T] = self._spec.schema
        if not isinstance(value, schema):
            raise TypeError(
                f"LazyConfig expected a {schema.__name__} instance, got {type(value).__name__}.",
            )
        self._state = _build_bound_state(value, schema, self._spec.plugins)

    def override(self, data: Mapping[str, Any]) -> OverrideScope:
        """Return a sync/async context manager overlaying *data* on reads through this handle (ADR 0063, 0066).

        Accepts nested dicts (``{"db": {"host": "x"}}``) or top-level dotted keys
        (``{"db.host": "x"}``), leaving keys inside nested mappings untouched so literal dots
        in mapping fields (such as labels) are preserved (ADR 0064). Raises ValueError eagerly
        on non-string keys, malformed dotted segments, or conflicting entries.

        When the handle is already bound, ``__enter__`` / ``__aenter__`` validates and
        memoizes the overlaid snapshot immediately so invalid overrides fail on entry without
        leaving the scope installed; when entered while unbound, validation defers until
        dereference after binding. Nested ``override()`` blocks merge on top of enclosing
        overrides for this handle and restore prior state on exit. Each returned
        ``OverrideScope`` is non-re-entrant (raises RuntimeError if entered while already
        active), isolated per thread and asyncio task, and never affects ``load()`` or other
        ``LazyConfig`` handles.
        """
        return OverrideScope(self._override_var, data, self._validate_override_if_bound)

    def _validate_override_if_bound(self, frame: _OverrideFrame) -> None:
        """Validate and memoize *frame* eagerly when bound, leaving unbound handles deferred."""
        state: _BoundState[T] | None = self._state
        if state is not None:
            _ = state.snapshot_for(frame)

    @contextmanager
    def bound_to(self, target: T | ResolutionSpec[T]) -> Generator[None, None, None]:
        """Bind to *target* (a config value or ResolutionSpec) for the block, then restore prior state (ADR 0059)."""
        previous: _BoundState[T] | None = self._state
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
        """Return True while bound and before reset() clears the state."""
        return self._state is not None

    def _resolve_active_target(self) -> T:
        """Return the active base or override-overlaid snapshot, or refuse if unbound."""
        state: _BoundState[T] | None = self._state
        if state is None:
            raise UnboundConfigError(_NOT_BOUND_MESSAGE)
        active_frame: _OverrideFrame | None = self._override_var.get()
        return state.base if active_frame is None else state.snapshot_for(active_frame)

    def _peek_base(self) -> T | None:
        """Return the bound base or None without raising (for __class__/__repr__ support)."""
        return None if self._state is None else self._state.base


def _require_attribute_schema(schema: type[object]) -> None:
    """Refuse schemaless, non-type, and TypedDict schemas on LazyConfig, whose proxy forwards attribute access."""
    require_schema_type(schema, caller="LazyConfig")
    if schema is SchemalessConfig or is_typed_dict(schema):
        raise SchemaError(_UNSUPPORTED_SCHEMA_MESSAGE)


def _require_matching_schema(spec_schema: type[object], expected: type[object]) -> None:
    """Verify *spec_schema* is supported and matches the LazyConfig handle's configured schema."""
    _require_attribute_schema(spec_schema)
    if spec_schema is not expected:
        raise SchemaError(
            f"LazyConfig expected a ResolutionSpec for {expected.__name__}, got {spec_schema.__name__}.",
        )


def _build_bound_state(base: T, schema: type[T], plugins: Plugins) -> _BoundState[T]:
    """Build a _BoundState pairing *base* with its adapter, secret paths, and mapping form."""
    manager: pluggy.PluginManager = make_plugin_manager(plugins)
    adapter: SchemaAdapter[T] = resolve_schema_adapter(manager, schema)
    try:
        dumped: object = cast("object", TypeAdapter(schema).dump_python(base))
    except PydanticSchemaGenerationError as error:
        raise SchemaError(
            "LazyConfig requires a Pydantic-serializable schema for override() overlays; "
            + f"{schema.__name__} is not serializable by Pydantic TypeAdapter.",
        ) from error
    try:
        base_mapping: dict[str, Any] = copy_str_keyed_mapping(dumped)
    except ValueError as error:
        raise TypeError(
            f"LazyConfig expected a mapping-serializable {schema.__name__} instance, got {type(base).__name__}.",
        ) from error
    return _BoundState(
        base=base,
        adapter=adapter,
        metadata=adapter.field_annotations(),
        secrets=secret_paths(schema),
        base_mapping=base_mapping,
    )


class _LazyProxy(Generic[T]):
    """Internal proxy object returned by LazyConfig.value.

    Forwards every attribute access to the wrapped config value after checking
    the handle's active override() scope. isinstance() works via __class__ forwarding.
    The same proxy instance is returned on every LazyConfig.value access so
    ``from myapp.config import config`` stays a stable reference.
    """

    def __init__(self, resolve_target: Callable[[], T], peek_base: Callable[[], T | None]) -> None:
        self._resolve_target: Callable[[], T] = resolve_target
        self._peek_base: Callable[[], T | None] = peek_base

    @override
    def __setattr__(self, name: str, value: object) -> None:
        if name in _PROXY_INTERNAL_ATTRIBUTES:
            super().__setattr__(name, value)
            return
        raise AttributeError("the config proxy is read-only; it forwards reads to the bound config value")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __copy__(self) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __getattr__(self, name: str) -> Any:  # pyright: ignore[reportAny]  # transparent proxy: forwards to the Any-typed wrapped value
        target: T = self._resolve_target()
        return getattr(target, name)  # pyright: ignore[reportAny]  # transparent proxy: wrapped value is Any-typed

    @property
    @override
    def __class__(self) -> type[object]:  # pyright: ignore[reportIncompatibleMethodOverride]  # transparent proxy: isinstance forwards to the wrapped type
        """Forward isinstance() checks to the wrapped value's class."""
        base: T | None = self._peek_base()
        return type(base) if base is not None else _LazyProxy

    @override
    def __repr__(self) -> str:
        base: T | None = self._peek_base()
        if base is None:
            return "<LazyConfig value: unbound>"
        return f"<LazyConfig value: bound to {type(base).__name__}>"
