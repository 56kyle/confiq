"""Live-reload configuration handle (ConfigHandle) with recursive frozen-schema validation."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import inspect
import weakref
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import TypeVar
from typing import cast

from confiq._imports import import_optional
from confiq._load import require_resolution_spec
from confiq._locks import ReentrancyGuard
from confiq._resolve import select_sync_sources
from confiq._schemaless import SchemalessConfig
from confiq._types import T
from confiq.adapter._kinds import is_base_model
from confiq.adapter._path_table import iter_nested_schemas
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import SchemaError


if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Callable
    from collections.abc import Sequence
    from types import ModuleType

    from blinker import Signal

    from confiq._load import ResolutionSpec


_SchemaT = TypeVar("_SchemaT")
_ASYNC_SUBSCRIBER_MESSAGE: str = (
    "reload() cannot run: an async subscriber is registered on this handle and would be skipped; "
    "drive it with reload_async()."
)
_SYNC_RETURNED_AWAITABLE_MESSAGE: str = (
    "reload() subscriber returned an awaitable after the snapshot swapped; "
    "drive async subscribers with reload_async()."
)


class ConfigHandle(Generic[T]):
    """Live-reload handle holding a ResolutionSpec and publishing frozen snapshots (design.md §8.2).

    Requires a recursively frozen schema so lock-free reads (design.md §9.1) cannot
    observe mutation (ADR 0051, 0057). Ships behind ``confiq[reload]`` (blinker).
    """

    def __init__(self, spec: ResolutionSpec[T]) -> None:
        """Construct a handle from *spec* synchronously (ADR 0018, 0057).

        Raises ImportError without ``confiq[reload]``, TypeError for non-ResolutionSpec
        inputs, SchemaError for unfrozen schemas, and AsyncRequiredError for participating
        async-only sources (use ConfigHandle.create_async()).
        """
        blinker: ModuleType = import_optional("blinker", extra="reload")
        require_resolution_spec(spec, caller="ConfigHandle()")
        _require_frozen_schema(spec.schema)
        _ = select_sync_sources(
            spec.sources,
            profile=spec.profile,
            alternative="ConfigHandle.create_async()",
            action="constructed",
        )
        initial: T = spec.load()
        self._init_state(spec, blinker, initial)

    @classmethod
    async def create_async(
        cls: type[ConfigHandle[Any]],
        spec: ResolutionSpec[_SchemaT],
    ) -> ConfigHandle[_SchemaT]:
        """Construct a handle from *spec* asynchronously via spec.load_async() (ADR 0057, 0061).

        Required for specs containing AsyncSources and preferred for non-blocking
        initialization inside an active event loop. Runs the same upfront blinker,
        ResolutionSpec, and recursive frozen-schema checks as __init__ before performing
        any I/O.
        """
        blinker: ModuleType = import_optional("blinker", extra="reload")
        require_resolution_spec(spec, caller="ConfigHandle.create_async()")
        _require_frozen_schema(spec.schema)
        initial: _SchemaT = await spec.load_async()
        return cls._from_loaded(spec, blinker, initial)

    @classmethod
    def _from_loaded(
        cls: type[ConfigHandle[Any]],
        spec: ResolutionSpec[_SchemaT],
        blinker: ModuleType,
        initial: _SchemaT,
    ) -> ConfigHandle[_SchemaT]:
        """Allocate and initialize a handle from an already-loaded snapshot."""
        instance: ConfigHandle[_SchemaT] = cls.__new__(cls)
        instance._init_state(spec, blinker, initial)
        return instance

    def _init_state(self, spec: ResolutionSpec[T], blinker: ModuleType, initial: T) -> None:
        """Initialize handle state identically for both sync and async constructors (ADR 0035)."""
        self._spec: ResolutionSpec[T] = spec
        self._guard: ReentrancyGuard = ReentrancyGuard()
        self._sync_signal: Signal = blinker.Signal()  # pyright: ignore[reportAny]  # optional-dep module attr is Any
        self._async_signal: Signal = blinker.Signal()  # pyright: ignore[reportAny]  # optional-dep module attr is Any
        self._current: T = initial

    @property
    def current(self) -> T:
        """Return the current configuration snapshot without locking (design.md §9.1)."""
        return self._current

    def reload(self) -> T:
        """Recompute, atomically swap, and notify sync subscribers inline (design.md §9.2-§9.3).

        Raises RuntimeError (via ReentrancyGuard) if called concurrently or re-entrantly,
        and AsyncRequiredError pointing to reload_async() if the spec contains a participating
        async-only source or if a live async subscriber is registered (or returns an awaitable).

        A failed recompute propagates and leaves current unchanged because the
        swap runs only after a successful load.
        """
        with self._guard:
            _ = select_sync_sources(
                self._spec.sources,
                profile=self._spec.profile,
                alternative="reload_async()",
                action="reloaded",
            )
            if self._live_async_receivers():
                raise AsyncRequiredError(_ASYNC_SUBSCRIBER_MESSAGE)
            updated: T = self._spec.load()
            previous: T = self._swap(updated)
            self._notify_sync_rejecting_awaitables(previous, updated)
            return updated

    async def reload_async(self) -> T:
        """Recompute asynchronously, swap atomically, and await async subscribers.

        Sync subscribers still run inline (design.md §9.3). If a sync-registered wrapper
        (such as a lambda) returns an awaitable, it is awaited alongside async subscribers.
        """
        with self._guard:
            updated: T = await self._spec.load_async()
            previous: T = self._swap(updated)
            pending: list[Awaitable[object]] = []
            try:
                self._notify_sync_collecting_awaitables(previous, updated, pending)
                for receiver in self._live_async_receivers():
                    pending.append(receiver(previous, updated))  # pyright: ignore[reportAny]  # blinker receiver returns Any
            except BaseException:
                _close_coroutines(pending)
                raise
            _ = await asyncio.gather(*pending)
            return updated

    def on_reload(
        self,
        subscriber: Callable[[T, T], object],
        *,
        weak: bool = False,
    ) -> Callable[[], None]:
        """Register *subscriber* to receive ``(old, new)`` on reload and return a disconnect callable.

        Holds a strong reference to *subscriber* by default (``weak=False``) so lambdas and
        local closures stay active until the returned disconnect callable is invoked (ADR 0063).
        Pass ``weak=True`` for blinker weak-reference semantics (auto-unsubscribing when the
        subscriber object is garbage-collected, even while the disconnect callable is retained).
        Registrations deduplicate by subscriber identity (set semantics), so disconnecting a
        duplicate registration removes the subscriber. Each returned disconnect callable is
        one-shot: calling a stale disconnect callable again does not affect later
        re-registrations. Coroutine subscribers route to the async signal and run only under
        ``reload_async()``.
        """
        signal: Signal = self._async_signal if _is_async_callable(subscriber) else self._sync_signal
        _ = signal.connect(subscriber, weak=weak)
        if weak:
            return _make_weak_disconnect(signal, subscriber)
        return _make_strong_disconnect(signal, subscriber)

    def _swap(self, updated: T) -> T:
        """Store *updated* as the current snapshot and return the previous one."""
        previous: T = self._current
        self._current = updated
        return previous

    def _notify_sync_rejecting_awaitables(self, previous: T, updated: T) -> None:
        """Invoke sync subscribers inline, closing and rejecting any returned awaitable (ADR 0035, 0066)."""
        for receiver in self._sync_signal.receivers_for(self):
            result: object = receiver(previous, updated)  # pyright: ignore[reportAny]  # blinker receiver returns Any
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise AsyncRequiredError(_SYNC_RETURNED_AWAITABLE_MESSAGE)

    def _notify_sync_collecting_awaitables(
        self,
        previous: T,
        updated: T,
        pending: list[Awaitable[object]],
    ) -> None:
        """Invoke sync subscribers inline, appending any returned awaitables to *pending*."""
        for receiver in self._sync_signal.receivers_for(self):
            result: object = receiver(previous, updated)  # pyright: ignore[reportAny]  # blinker receiver returns Any
            if inspect.isawaitable(result):
                pending.append(result)

    def _live_async_receivers(self) -> list[Callable[..., Any]]:
        """Return currently live async subscribers (blinker prunes dead weak references)."""
        return list(self._async_signal.receivers_for(self))


def _close_coroutines(pending: Sequence[Awaitable[object]]) -> None:
    """Close any unawaited coroutine objects in *pending* after a partial notification failure."""
    for item in pending:
        if inspect.iscoroutine(item):
            item.close()


def _is_async_callable(subscriber: object) -> bool:
    """Report whether invoking *subscriber* returns a coroutine (functions, methods, partials, async __call__)."""
    if not callable(subscriber):
        return False
    target: object = subscriber
    seen: set[int] = set()
    retained: list[object] = []
    while target is not None and id(target) not in seen:
        seen.add(id(target))
        retained.append(target)
        if inspect.iscoroutinefunction(target):
            return True
        target = _unwrap_callable_step(target)
    return False


_PARTIAL_WRAPPER_TYPES: tuple[type[object], ...] = (functools.partial, functools.partialmethod)
_METHOD_DESCRIPTOR_TYPES: tuple[type[object], ...] = (staticmethod, classmethod)


def _unwrap_callable_step(target: object) -> object:
    """Advance one wrapper hop (partial, partialmethod, staticmethod, classmethod, or static __call__)."""
    if isinstance(target, _PARTIAL_WRAPPER_TYPES):
        return getattr(target, "func", None)
    if isinstance(target, _METHOD_DESCRIPTOR_TYPES):
        return getattr(target, "__func__", None)
    partial_owner: object = getattr(target, "_partialmethod", None)
    if isinstance(partial_owner, _PARTIAL_WRAPPER_TYPES):
        return getattr(partial_owner, "func", None)
    if isinstance(target, type) or not callable(target):
        return None
    # inspect.getattr_static is typed as Any in typeshed; narrow immediately to object.
    return cast("object", inspect.getattr_static(type(target), "__call__", None))


def _make_strong_disconnect(
    signal: Signal,
    subscriber: Callable[..., object],
) -> Callable[[], None]:
    """Build a one-shot disconnect callable that releases its references on disconnect (ADR 0067)."""
    active_signal: Signal | None = signal
    target: Callable[..., object] | None = subscriber

    def _disconnect() -> None:
        nonlocal active_signal, target
        if active_signal is None or target is None:
            return
        current_signal: Signal = active_signal
        current_target: Callable[..., object] = target
        active_signal = None
        target = None
        current_signal.disconnect(current_target)

    return _disconnect


def _make_weak_disconnect(
    signal: Signal,
    subscriber: Callable[..., object],
) -> Callable[[], None]:
    """Build a one-shot disconnect callable that holds only a weak reference to *subscriber* (ADR 0067)."""
    active_signal: Signal | None = signal
    subscriber_ref: Callable[[], Callable[..., object] | None] | None = (
        weakref.WeakMethod(subscriber) if inspect.ismethod(subscriber) else weakref.ref(subscriber)
    )

    def _disconnect() -> None:
        nonlocal active_signal, subscriber_ref
        if active_signal is None or subscriber_ref is None:
            return
        current_signal: Signal = active_signal
        ref: Callable[[], Callable[..., object] | None] = subscriber_ref
        active_signal = None
        subscriber_ref = None
        target: Callable[..., object] | None = ref()
        if target is not None:
            current_signal.disconnect(target)

    return _disconnect


def _require_frozen_schema(schema: type[object]) -> None:
    """Refuse a schema whose root or any nested schema struct is mutable (ADR 0051, 0057, 0062).

    Validates the root schema and every reachable nested BaseModel, pydantic or stdlib
    dataclass, and TypedDict (refusing schemaless and TypedDicts). Ordinary
    collection fields (list, dict, set) remain allowed per Python's shallow-container
    boundary.
    """
    if schema is SchemalessConfig:
        raise SchemaError(
            "ConfigHandle requires a frozen schema; a schemaless config has no immutable snapshot. "
            + "Use a frozen pydantic model (model_config = ConfigDict(frozen=True)) or a frozen dataclass.",
        )
    _require_frozen_type(schema, path=None)
    for nested in iter_nested_schemas(schema):
        _require_frozen_type(nested.schema, path=nested.path)


def _require_frozen_type(schema: type[object], *, path: str | None) -> None:
    """Verify that a single schema class (root or nested at *path*) is frozen (ADR 0057)."""
    subject: str = schema.__name__ if path is None else f"nested schema {path!r} ({schema.__name__})"
    if is_base_model(schema):
        if not schema.model_config.get("frozen", False):
            raise SchemaError(
                f"ConfigHandle requires a frozen schema; {subject} is not frozen. "
                + "Set model_config = ConfigDict(frozen=True).",
            )
        return
    if dataclasses.is_dataclass(schema):
        dataclass_params: object = getattr(schema, "__dataclass_params__", None)
        if not getattr(dataclass_params, "frozen", False):
            kind_prefix: str = "dataclass " if path is None else ""
            raise SchemaError(
                f"ConfigHandle requires a frozen schema; {kind_prefix}{subject} is not frozen. "
                + "Declare it with @dataclass(frozen=True).",
            )
        return
    raise SchemaError(
        f"ConfigHandle requires a frozen schema; {subject} cannot express frozenness. "
        + "Use a frozen pydantic model (model_config = ConfigDict(frozen=True)) or a frozen dataclass.",
    )
