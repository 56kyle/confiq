"""Integration tests pinning the Stage 8 live-reload handle (`confiq.ConfigHandle`).

These drive real load()/load_async() cycles through the assembled resolver. A test-local
mutable source stands in for a live backing store (MemorySource deep-copies at construction,
so it cannot change between reloads); frozen schemas satisfy the immutable-snapshot contract
that the lock-free read depends on (design.md §8-9). Async paths run via asyncio.run inside
sync tests, matching the repo convention (no pytest-asyncio).
"""

from __future__ import annotations

import asyncio
import functools
import gc
import re
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass as pydantic_dataclass
from typing_extensions import TypedDict
from typing_extensions import assert_type

from confiq import ConfigHandle
from confiq import MutableMemorySource
from confiq import ResolutionSpec
from confiq import SchemalessConfig
from confiq._handle import _ASYNC_SUBSCRIBER_MESSAGE
from confiq._handle import _SYNC_RETURNED_AWAITABLE_MESSAGE
from confiq._locks import _REENTRY_MESSAGE
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import SchemaError
from tests.helpers import AsyncMemorySource


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from typing import Any
    from typing import ClassVar


class FrozenPort(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    port: int


@dataclass(frozen=True)
class FrozenPortDataclass:
    port: int


class MutablePort(BaseModel):
    port: int


@dataclass
class MutablePortDataclass:
    port: int


@pydantic_dataclass(frozen=True)
class FrozenPortPydanticDataclass:
    port: int


@pydantic_dataclass
class MutablePortPydanticDataclass:
    port: int


class PortTypedDict(TypedDict):
    port: int


def _frozen_handle(source: MutableMemorySource) -> ConfigHandle[FrozenPort]:
    return ConfigHandle(ResolutionSpec(FrozenPort, [source]))


def test_construction_eagerly_loads_a_valid_current_snapshot() -> None:
    handle = _frozen_handle(MutableMemorySource({"port": 1}))

    assert handle.current.port == 1


def test_reload_swaps_current_to_a_fresh_snapshot_and_returns_it() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    source.replace({"port": 2})
    returned = handle.reload()

    assert returned.port == 2
    assert handle.current.port == 2
    assert returned == handle.current


def test_on_reload_fires_with_the_previous_and_new_snapshots() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    received: list[tuple[FrozenPort, FrozenPort]] = []

    def subscriber(old: FrozenPort, new: FrozenPort) -> None:
        received.append((old, new))

    handle.on_reload(subscriber)
    source.replace({"port": 2})
    handle.reload()

    assert received == [(FrozenPort(port=1), FrozenPort(port=2))]


def test_disconnect_stops_a_subscriber_while_a_sibling_keeps_firing() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    dropped: list[tuple[FrozenPort, FrozenPort]] = []
    kept: list[tuple[FrozenPort, FrozenPort]] = []

    def dropped_subscriber(old: FrozenPort, new: FrozenPort) -> None:
        dropped.append((old, new))

    def kept_subscriber(old: FrozenPort, new: FrozenPort) -> None:
        kept.append((old, new))

    disconnect = handle.on_reload(dropped_subscriber)
    handle.on_reload(kept_subscriber)
    disconnect()
    source.replace({"port": 2})
    handle.reload()

    assert dropped == []
    assert kept == [(FrozenPort(port=1), FrozenPort(port=2))]


def test_reload_skips_a_weakly_collected_subscriber() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    fired: list[tuple[FrozenPort, FrozenPort]] = []

    class _Subscriber:
        def __init__(self, sink: list[tuple[FrozenPort, FrozenPort]]) -> None:
            self.sink: list[tuple[FrozenPort, FrozenPort]] = sink

        def on_reload(self, old: FrozenPort, new: FrozenPort) -> None:
            self.sink.append((old, new))

    subscriber = _Subscriber(fired)
    disconnect = handle.on_reload(subscriber.on_reload, weak=True)
    del subscriber
    gc.collect()

    source.replace({"port": 2})
    handle.reload()
    disconnect()

    assert fired == []


def test_weak_disconnect_stops_a_live_subscriber() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    fired: list[tuple[FrozenPort, FrozenPort]] = []

    def subscriber(old: FrozenPort, new: FrozenPort) -> None:
        fired.append((old, new))

    disconnect = handle.on_reload(subscriber, weak=True)
    disconnect()
    source.replace({"port": 2})
    handle.reload()

    assert fired == []


def test_on_reload_holds_strong_reference_by_default_so_lambda_survives_gc() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    fired: list[tuple[FrozenPort, FrozenPort]] = []

    _ = handle.on_reload(lambda old, new: fired.append((old, new)))
    gc.collect()

    source.replace({"port": 2})
    handle.reload()

    assert fired == [(FrozenPort(port=1), FrozenPort(port=2))]


def test_reentrant_sync_subscriber_fast_fails_with_runtime_error() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    def reentrant(_old: FrozenPort, _new: FrozenPort) -> None:
        _ = handle.reload()

    handle.on_reload(reentrant)
    source.replace({"port": 2})

    with pytest.raises(RuntimeError, match=re.escape(_REENTRY_MESSAGE)):
        handle.reload()


def test_reload_refuses_when_a_live_async_subscriber_is_registered() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    async def _async_subscriber(_old: FrozenPort, _new: FrozenPort) -> None:
        return None

    handle.on_reload(_async_subscriber)

    with pytest.raises(AsyncRequiredError, match=re.escape(_ASYNC_SUBSCRIBER_MESSAGE)):
        handle.reload()


@pytest.mark.parametrize(
    "schema",
    [MutablePort, MutablePortDataclass, MutablePortPydanticDataclass, PortTypedDict, SchemalessConfig],
    ids=[
        "non-frozen-model",
        "non-frozen-dataclass",
        "non-frozen-pydantic-dataclass",
        "typed-dict",
        "schemaless",
    ],
)
def test_construction_refuses_a_non_frozen_schema(schema: type[Any]) -> None:
    with pytest.raises(SchemaError):
        ConfigHandle(ResolutionSpec(schema, [MutableMemorySource({"port": 1})]))


def test_construction_accepts_a_frozen_model() -> None:
    handle: ConfigHandle[FrozenPort] = ConfigHandle(ResolutionSpec(FrozenPort, [MutableMemorySource({"port": 1})]))

    assert handle.current.port == 1


def test_construction_accepts_a_frozen_dataclass() -> None:
    handle: ConfigHandle[FrozenPortDataclass] = ConfigHandle(
        ResolutionSpec(FrozenPortDataclass, [MutableMemorySource({"port": 1})]),
    )

    assert handle.current.port == 1


def test_construction_accepts_a_frozen_pydantic_dataclass() -> None:
    handle: ConfigHandle[FrozenPortPydanticDataclass] = ConfigHandle(
        ResolutionSpec(FrozenPortPydanticDataclass, [MutableMemorySource({"port": 1})]),
    )

    assert handle.current.port == 1


def test_reload_async_swaps_current_and_awaits_an_async_subscriber() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    awaited: list[tuple[FrozenPort, FrozenPort]] = []

    async def _async_subscriber(old: FrozenPort, new: FrozenPort) -> None:
        awaited.append((old, new))

    handle.on_reload(_async_subscriber)

    async def scenario() -> FrozenPort:
        source.replace({"port": 2})
        return await handle.reload_async()

    returned = asyncio.run(scenario())

    assert returned.port == 2
    assert handle.current.port == 2
    assert awaited == [(FrozenPort(port=1), FrozenPort(port=2))]


def test_reload_async_still_fires_sync_subscribers_inline() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    fired: list[tuple[FrozenPort, FrozenPort]] = []

    def subscriber(old: FrozenPort, new: FrozenPort) -> None:
        fired.append((old, new))

    handle.on_reload(subscriber)

    async def scenario() -> None:
        source.replace({"port": 2})
        _ = await handle.reload_async()

    asyncio.run(scenario())

    assert fired == [(FrozenPort(port=1), FrozenPort(port=2))]


def test_reentrant_async_subscriber_fast_fails_with_runtime_error() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    async def _reentrant(_old: FrozenPort, _new: FrozenPort) -> None:
        _ = await handle.reload_async()

    handle.on_reload(_reentrant)

    async def scenario() -> None:
        source.replace({"port": 2})
        _ = await handle.reload_async()

    with pytest.raises(RuntimeError, match=re.escape(_REENTRY_MESSAGE)):
        asyncio.run(scenario())


class _MutableAsyncSource:
    """A live async-only source whose fetched data can be reassigned between async reloads."""

    def __init__(self, data: Mapping[str, Any], name: str = "async-mutable") -> None:
        self.data: Mapping[str, Any] = data
        self._name: str = name
        self.fetch_calls: int = 0

    @property
    def name(self) -> str:
        return self._name

    @property
    def profile(self) -> str | None:
        return None

    async def fetch_async(self) -> Mapping[str, Any]:
        self.fetch_calls += 1
        return dict(self.data)


class _FrozenNestedModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    host: str


class _FrozenWithContainers(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    nested: _FrozenNestedModel
    tags: list[str]
    labels: dict[str, str]


class _FrozenWithMutableNestedModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    nested: MutablePort


class _FrozenWithMutableNestedDataclass(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    nested: MutablePortDataclass


class _FrozenWithMutableNestedPydanticDataclass(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    nested: MutablePortPydanticDataclass


class _FrozenWithNestedTypedDict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    nested: PortTypedDict


class _FrozenMidWithMutableLeaf(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    leaf: MutablePort


class _FrozenDeepRoot(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    mid: _FrozenMidWithMutableLeaf


def test_create_async_loads_async_source_and_supports_reload_async() -> None:
    source = _MutableAsyncSource({"port": 1})

    async def scenario() -> tuple[int, int]:
        handle = await ConfigHandle.create_async(ResolutionSpec(FrozenPort, [source]))
        first = handle.current.port
        source.data = {"port": 2}
        reloaded = await handle.reload_async()
        return first, reloaded.port

    first, second = asyncio.run(scenario())

    assert (first, second) == (1, 2)


def test_create_async_refuses_non_frozen_schema_before_fetching_sources() -> None:
    source = _MutableAsyncSource({"port": 1})

    async def scenario() -> None:
        _ = await ConfigHandle.create_async(ResolutionSpec(MutablePort, [source]))

    with pytest.raises(SchemaError):
        asyncio.run(scenario())

    assert source.fetch_calls == 0


def test_sync_reload_on_async_source_handle_refuses_pointing_to_reload_async() -> None:
    source = _MutableAsyncSource({"port": 1})
    handle = asyncio.run(ConfigHandle.create_async(ResolutionSpec(FrozenPort, [source])))

    with pytest.raises(AsyncRequiredError) as exc_info:
        handle.reload()

    message = str(exc_info.value)
    assert "async-mutable" in message
    assert "reload_async" in message


def test_sync_construction_on_async_source_refuses_pointing_to_create_async() -> None:
    source = _MutableAsyncSource({"port": 1})

    with pytest.raises(AsyncRequiredError) as exc_info:
        ConfigHandle(ResolutionSpec(FrozenPort, [source]))

    message = str(exc_info.value)
    assert "async-mutable" in message
    assert "ConfigHandle.create_async()" in message


@pytest.mark.parametrize(
    ("schema", "expected_path"),
    [
        pytest.param(_FrozenWithMutableNestedModel, "nested", id="mutable-nested-model"),
        pytest.param(_FrozenWithMutableNestedDataclass, "nested", id="mutable-nested-dataclass"),
        pytest.param(_FrozenWithMutableNestedPydanticDataclass, "nested", id="mutable-nested-pydantic-dataclass"),
        pytest.param(_FrozenWithNestedTypedDict, "nested", id="nested-typeddict"),
        pytest.param(_FrozenDeepRoot, "mid.leaf", id="deeply-nested-mutable-model"),
    ],
)
def test_construction_refuses_mutable_nested_schema_naming_path(
    schema: type[Any],
    expected_path: str,
) -> None:
    with pytest.raises(SchemaError) as exc_info:
        ConfigHandle(ResolutionSpec(schema, [MutableMemorySource({})]))

    assert expected_path in str(exc_info.value)


def test_construction_accepts_recursively_frozen_schema_with_collection_fields() -> None:
    source = MutableMemorySource({"nested": {"host": "db"}, "tags": ["a"], "labels": {"env": "prod"}})
    handle: ConfigHandle[_FrozenWithContainers] = ConfigHandle(ResolutionSpec(_FrozenWithContainers, [source]))

    assert handle.current.nested.host == "db"
    assert handle.current.tags == ["a"]
    assert handle.current.labels == {"env": "prod"}


def test_mutable_memory_source_drives_config_handle_reload_and_subscribers() -> None:
    source = MutableMemorySource({"nested": {"host": "db-1"}, "tags": ["a"], "labels": {"env": "dev"}})
    handle: ConfigHandle[_FrozenWithContainers] = ConfigHandle(ResolutionSpec(_FrozenWithContainers, [source]))
    transitions: list[tuple[str, str]] = []

    def _on_reload(old: _FrozenWithContainers, new: _FrozenWithContainers) -> None:
        transitions.append((old.nested.host, new.nested.host))

    disconnect = handle.on_reload(_on_reload)
    try:
        source.update({"nested": {"host": "db-2"}})
        updated = handle.reload()
        assert updated.nested.host == "db-2"
        assert updated.labels == {"env": "dev"}

        source.replace({"nested": {"host": "db-3"}, "tags": ["b"], "labels": {"env": "prod"}})
        replaced = handle.reload()
        assert replaced.nested.host == "db-3"
        assert replaced.tags == ["b"]
    finally:
        disconnect()

    assert transitions == [("db-1", "db-2"), ("db-2", "db-3")]


def test_construction_refuses_non_resolution_spec_input() -> None:
    with pytest.raises(TypeError, match=r"ConfigHandle\(\) expected a ResolutionSpec, got class FrozenPort"):
        ConfigHandle(FrozenPort)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_create_async_refuses_non_resolution_spec_input() -> None:
    with pytest.raises(
        TypeError,
        match=r"ConfigHandle\.create_async\(\) expected a ResolutionSpec, got class FrozenPort",
    ):
        _ = asyncio.run(ConfigHandle.create_async(FrozenPort))  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_create_async_infers_generic_type_without_explicit_annotation() -> None:
    spec = ResolutionSpec(FrozenPort, [_MutableAsyncSource({"port": 7})])

    async def scenario() -> int:
        handle = await ConfigHandle.create_async(spec)
        _ = assert_type(handle, ConfigHandle[FrozenPort])
        return handle.current.port

    assert asyncio.run(scenario()) == 7


class _AsyncCallableObserver:
    def __init__(self, events: list[tuple[int, int]]) -> None:
        self._events: list[tuple[int, int]] = events

    async def __call__(self, old: FrozenPort, new: FrozenPort) -> None:
        await asyncio.sleep(0)
        self._events.append((old.port, new.port))


class _TaggedAsyncCallableObserver:
    def __init__(self, events: list[tuple[int, int]]) -> None:
        self._events: list[tuple[int, int]] = events

    async def __call__(self, _tag: str, old: FrozenPort, new: FrozenPort) -> None:
        await asyncio.sleep(0)
        self._events.append((old.port, new.port))


@pytest.mark.parametrize("use_partial", [pytest.param(False, id="direct-callable"), pytest.param(True, id="partial-callable")])
def test_on_reload_detects_async_callable_instance_and_partial(use_partial: bool) -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    events: list[tuple[int, int]] = []
    subscriber: Callable[[FrozenPort, FrozenPort], object] = (
        functools.partial(_TaggedAsyncCallableObserver(events), "p")
        if use_partial
        else _AsyncCallableObserver(events)
    )
    disconnect = handle.on_reload(subscriber)

    with pytest.raises(AsyncRequiredError, match=re.escape(_ASYNC_SUBSCRIBER_MESSAGE)):
        _ = handle.reload()

    async def scenario() -> None:
        source.replace({"port": 2})
        _ = await handle.reload_async()

    asyncio.run(scenario())
    assert events == [(1, 2)]

    disconnect()
    source.replace({"port": 3})
    assert handle.reload().port == 3


def test_on_reload_weak_async_callable_instance_auto_unsubscribes_after_gc() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    events: list[tuple[int, int]] = []
    observer: _AsyncCallableObserver | None = _AsyncCallableObserver(events)
    disconnect = handle.on_reload(observer, weak=True)

    with pytest.raises(AsyncRequiredError, match=re.escape(_ASYNC_SUBSCRIBER_MESSAGE)):
        _ = handle.reload()

    observer = None
    _ = gc.collect()

    source.replace({"port": 2})
    assert handle.reload().port == 2
    disconnect()


def test_sync_reload_rejects_coroutine_returned_by_lambda_without_warning(
    recwarn: pytest.WarningsRecorder,
) -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    observed: list[tuple[int, int]] = []

    async def _record(old: FrozenPort, new: FrozenPort) -> None:
        await asyncio.sleep(0)
        observed.append((old.port, new.port))

    disconnect = handle.on_reload(lambda old, new: _record(old, new))
    try:
        source.replace({"port": 2})
        with pytest.raises(AsyncRequiredError, match=re.escape(_SYNC_RETURNED_AWAITABLE_MESSAGE)):
            _ = handle.reload()
    finally:
        disconnect()

    _ = gc.collect()
    assert handle.current.port == 2
    assert observed == []
    assert list(recwarn) == []


def test_reload_async_awaits_coroutine_returned_by_lambda() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    observed: list[tuple[int, int]] = []

    async def _record(old: FrozenPort, new: FrozenPort) -> None:
        await asyncio.sleep(0)
        observed.append((old.port, new.port))

    disconnect = handle.on_reload(lambda old, new: _record(old, new))
    try:

        async def scenario() -> FrozenPort:
            source.replace({"port": 3})
            return await handle.reload_async()

        updated = asyncio.run(scenario())
    finally:
        disconnect()

    assert updated.port == 3
    assert observed == [(1, 3)]


def test_reload_async_closes_collected_coroutines_when_later_sync_subscriber_raises(
    recwarn: pytest.WarningsRecorder,
) -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    async def _record(_old: FrozenPort, _new: FrozenPort) -> None:
        await asyncio.sleep(0)

    def _boom(_old: FrozenPort, _new: FrozenPort) -> None:
        raise ValueError("subscriber failed")

    disconnect_lambda = handle.on_reload(lambda old, new: _record(old, new))
    disconnect_boom = handle.on_reload(_boom)
    try:

        async def scenario() -> None:
            source.replace({"port": 2})
            _ = await handle.reload_async()

        with pytest.raises(ValueError, match="subscriber failed"):
            asyncio.run(scenario())
    finally:
        disconnect_lambda()
        disconnect_boom()

    _ = gc.collect()
    assert list(recwarn) == []


@pytest.mark.parametrize("weak", [pytest.param(False, id="strong"), pytest.param(True, id="weak")])
def test_stale_disconnect_does_not_unsubscribe_later_reregistration(weak: bool) -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)
    seen: list[tuple[int, int]] = []

    def _subscriber(old: FrozenPort, new: FrozenPort) -> None:
        seen.append((old.port, new.port))

    first_disconnect = handle.on_reload(_subscriber, weak=weak)
    first_disconnect()
    second_disconnect = handle.on_reload(_subscriber, weak=weak)
    first_disconnect()

    source.replace({"port": 2})
    _ = handle.reload()
    assert seen == [(1, 2)]

    second_disconnect()
    source.replace({"port": 3})
    _ = handle.reload()
    assert seen == [(1, 2)]


def test_strong_disconnect_releases_reference_to_subscriber() -> None:
    source = MutableMemorySource({"port": 1})
    handle = _frozen_handle(source)

    class _Observer:
        def __call__(self, _old: FrozenPort, _new: FrozenPort) -> None:
            return None

    observer: _Observer | None = _Observer()
    observer_ref = weakref.ref(observer)
    disconnect = handle.on_reload(observer)
    disconnect()
    observer = None
    _ = gc.collect()

    assert observer_ref() is None
    disconnect()


def test_sync_handle_skips_profile_excluded_async_source() -> None:
    source = MutableMemorySource({"port": 1}, name="base")
    dev_async = AsyncMemorySource({"port": 99}, name="dev-vault", profile="dev")

    prod_handle = ConfigHandle(ResolutionSpec(FrozenPort, [source, dev_async], profile="prod"))
    assert prod_handle.current.port == 1

    source.replace({"port": 2})
    assert prod_handle.reload().port == 2

    default_handle = ConfigHandle(ResolutionSpec(FrozenPort, [source, dev_async]))
    assert default_handle.current.port == 2


def test_sync_handle_and_reload_reject_matching_profile_async_source() -> None:
    source = MutableMemorySource({"port": 1}, name="base")
    dev_async = AsyncMemorySource({"port": 99}, name="dev-vault", profile="dev")
    dev_spec = ResolutionSpec(FrozenPort, [source, dev_async], profile="dev")

    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*ConfigHandle\.create_async\(\)"):
        _ = ConfigHandle(dev_spec)

    async_handle = asyncio.run(ConfigHandle.create_async(dev_spec))
    assert async_handle.current.port == 99
    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*reload_async\(\)"):
        _ = async_handle.reload()
