"""Unit tests pinning ConfigHandle helpers (`confiq._handle`)."""

from __future__ import annotations

import functools

import pytest

from confiq._handle import _is_async_callable


async def _async_fn(_old: object, _new: object) -> None:
    return None


def _sync_fn(_old: object, _new: object) -> None:
    return None


class _AsyncMethodHolder:
    async def on_reload(self, _old: object, _new: object) -> None:
        return None


class _SyncMethodHolder:
    def on_reload(self, _old: object, _new: object) -> None:
        return None


class _AsyncCallable:
    async def __call__(self, _old: object, _new: object) -> None:
        return None


class _SyncCallable:
    def __call__(self, _old: object, _new: object) -> None:
        return None


class _PartialMethodAsyncCallable:
    async def _run(self, _tag: str, _old: object, _new: object) -> None:
        return None

    __call__ = functools.partialmethod(_run, "tag")
    on_reload = functools.partialmethod(_run, "method")


class _DelegatedAsyncCallable:
    __call__ = _AsyncCallable()


def _make_shadowed_sync_callable() -> _SyncCallable:
    instance = _SyncCallable()
    instance.__dict__["__call__"] = _async_fn
    return instance


@pytest.mark.parametrize(
    ("subscriber", "expected"),
    [
        pytest.param(_async_fn, True, id="async-function"),
        pytest.param(_AsyncMethodHolder().on_reload, True, id="bound-async-method"),
        pytest.param(_AsyncCallable(), True, id="async-callable-instance"),
        pytest.param(functools.partial(_async_fn, 1), True, id="partial-async-function"),
        pytest.param(functools.partial(functools.partial(_AsyncCallable(), 1)), True, id="nested-partial-async-callable"),
        pytest.param(_PartialMethodAsyncCallable(), True, id="partialmethod-async-callable"),
        pytest.param(_PartialMethodAsyncCallable().on_reload, True, id="bound-partialmethod-async-method"),
        pytest.param(_DelegatedAsyncCallable(), True, id="delegated-async-callable"),
        pytest.param(_sync_fn, False, id="sync-function"),
        pytest.param(_SyncMethodHolder().on_reload, False, id="bound-sync-method"),
        pytest.param(_SyncCallable(), False, id="sync-callable-instance"),
        pytest.param(functools.partial(_sync_fn, 1), False, id="partial-sync-function"),
        pytest.param(functools.partialmethod(_async_fn, 1), False, id="bare-non-callable-partialmethod"),
        pytest.param(_AsyncCallable, False, id="async-callable-class"),
        pytest.param(_make_shadowed_sync_callable(), False, id="instance-dict-call-shadow"),
        pytest.param("not-callable", False, id="non-callable"),
    ],
)
def test__is_async_callable_classifies_callables_accurately(subscriber: object, expected: bool) -> None:
    assert _is_async_callable(subscriber) is expected
