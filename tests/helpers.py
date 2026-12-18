"""Shared test schemas and test doubles used across unit and integration suites."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import final

from pydantic import BaseModel


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence


_EXPLICIT_PARAMETER_SOURCE = "COMMANDLINE"


class SinglePort(BaseModel):
    """Minimal single-field schema used across loading and resolution tests."""

    port: int


class DbConfig(BaseModel):
    """Minimal nested endpoint schema shared across resolution, lazy, and async tests."""

    host: str
    port: int


@final
class AsyncMemorySource:
    """Async-only in-memory source implementing fetch_async() without fetch() (ADR 0047).

    Deep-copies on init and fetch so neither caller nor input can corrupt internal state,
    matching MemorySource's contract.
    """

    def __init__(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        name: str = "async-memory",
        profile: str | None = None,
    ) -> None:
        """Store a deep copy of *data* alongside the source's name and profile."""
        self._data: dict[str, Any] = copy.deepcopy(dict(data)) if data is not None else {}
        self.name: str = name
        self.profile: str | None = profile

    async def fetch_async(self) -> Mapping[str, Any]:
        """Return a deep copy of the stored mapping asynchronously."""
        return copy.deepcopy(self._data)


@final
class DualSource:
    """Source implementing both fetch() and fetch_async() to test sync/async color preference."""

    def __init__(
        self,
        *,
        sync_data: Mapping[str, Any] | None = None,
        async_data: Mapping[str, Any] | None = None,
        name: str = "dual",
        profile: str | None = None,
    ) -> None:
        """Store distinct sync and async payloads to verify color-specific dispatch."""
        self._sync_data: dict[str, Any] = copy.deepcopy(dict(sync_data)) if sync_data is not None else {}
        self._async_data: dict[str, Any] = copy.deepcopy(dict(async_data)) if async_data is not None else {}
        self.name: str = name
        self.profile: str | None = profile

    def fetch(self) -> Mapping[str, Any]:
        """Return the sync payload."""
        return copy.deepcopy(self._sync_data)

    async def fetch_async(self) -> Mapping[str, Any]:
        """Return the async payload."""
        return copy.deepcopy(self._async_data)


@final
@dataclass
class FakeParam:
    """Minimal parameter double satisfying confiq's CommandContext capture protocol."""

    name: str | None


@final
@dataclass
class FakeParamSource:
    """Minimal parameter-source double exposing the enum member's name."""

    name: str


@final
@dataclass
class FakeCommand:
    """Minimal command double exposing its parameters and optional callback."""

    params: Sequence[FakeParam]
    callback: Callable[..., object] | None = None


@final
class FakeCommandContext:
    """Minimal object satisfying CommandContext for unit testing CLI binding capture without Click/Typer.

    When *sources* is omitted, every parameter in *params* reports ``COMMANDLINE`` (explicitly set).
    """

    def __init__(
        self,
        params: Mapping[str, object],
        sources: Mapping[str, str | None] | None = None,
        callback: Callable[..., object] | None = None,
        extra_params: Sequence[FakeParam] = (),
    ) -> None:
        """Build a fake Click/Typer command context from parameter values and optional source names."""
        self.params: Mapping[str, object] = params
        self._sources: Mapping[str, str | None] | None = sources
        self.command: FakeCommand = FakeCommand(
            [FakeParam(name) for name in params] + list(extra_params),
            callback=callback,
        )

    def get_parameter_source(self, name: str) -> FakeParamSource | None:
        """Return the configured parameter source for *name*, defaulting to COMMANDLINE."""
        if self._sources is None:
            return FakeParamSource(_EXPLICIT_PARAMETER_SOURCE)
        source_name = self._sources.get(name)
        return None if source_name is None else FakeParamSource(source_name)
