"""ContextVar-based scoped configuration overrides for LazyConfig.

The sole core reader is the LazyConfig proxy; load() never consults this overlay (ADR 0028).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING
from typing import Any


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from collections.abc import Generator
    from collections.abc import Mapping
    from contextvars import Token


_OVERRIDE_VAR: ContextVar[Mapping[str, Any] | None] = ContextVar("_confiq_override", default=None)


@contextmanager
def override(data: Mapping[str, Any]) -> Generator[None, None, None]:
    """Install a scoped data overlay for the LazyConfig proxy; inner overrides replace outer ones (ADR 0028)."""
    token: Token[Mapping[str, Any] | None] = _OVERRIDE_VAR.set(data)
    try:
        yield
    finally:
        _OVERRIDE_VAR.reset(token)


@asynccontextmanager
async def async_override(data: Mapping[str, Any]) -> AsyncGenerator[None, None]:
    """Install an async-scoped data overlay that propagates within the current task across await."""
    token: Token[Mapping[str, Any] | None] = _OVERRIDE_VAR.set(data)
    try:
        yield
    finally:
        _OVERRIDE_VAR.reset(token)


def current_override() -> Mapping[str, Any] | None:
    """Return the active override mapping, or None when no override is in scope (ADR 0028)."""
    return _OVERRIDE_VAR.get()
