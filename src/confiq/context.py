"""ContextVar-based scoped configuration overrides for LazyConfig.

The sole core reader is the LazyConfig proxy; load() never consults this overlay (ADR 0028).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from confiq._paths import validate_str_keyed_mapping


if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from collections.abc import Generator
    from collections.abc import Mapping
    from contextvars import Token


__all__: list[str] = [
    "async_override",
    "current_override",
    "override",
]


@dataclass(frozen=True, eq=False)
class OverrideFrame:
    """Weak-referenceable, identity-hashed frame holding a copied scoped override mapping."""

    data: Mapping[str, Any]


_OVERRIDE_VAR: ContextVar[OverrideFrame | None] = ContextVar("_confiq_override", default=None)


@contextmanager
def override(data: Mapping[str, Any]) -> Generator[None, None, None]:
    """Install a scoped data overlay for the LazyConfig proxy; inner overrides replace outer ones (ADR 0028)."""
    frame: OverrideFrame = OverrideFrame(data=deepcopy(validate_str_keyed_mapping(data)))
    token: Token[OverrideFrame | None] = _OVERRIDE_VAR.set(frame)
    try:
        yield
    finally:
        _OVERRIDE_VAR.reset(token)


@asynccontextmanager
async def async_override(data: Mapping[str, Any]) -> AsyncGenerator[None, None]:
    """Install an async-scoped data overlay that propagates within the current task across await."""
    frame: OverrideFrame = OverrideFrame(data=deepcopy(validate_str_keyed_mapping(data)))
    token: Token[OverrideFrame | None] = _OVERRIDE_VAR.set(frame)
    try:
        yield
    finally:
        _OVERRIDE_VAR.reset(token)


def current_override_frame() -> OverrideFrame | None:
    """Return the active OverrideFrame for identity-keyed weak memoization, or None."""
    return _OVERRIDE_VAR.get()


def current_override() -> Mapping[str, Any] | None:
    """Return the active override mapping, or None when no override is in scope (ADR 0028)."""
    frame: OverrideFrame | None = _OVERRIDE_VAR.get()
    return None if frame is None else frame.data
