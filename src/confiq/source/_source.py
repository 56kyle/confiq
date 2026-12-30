"""Protocols and binding structures for configuration sources."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeAlias

from typing_extensions import Protocol
from typing_extensions import runtime_checkable


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq._cli import ConfigBind


@runtime_checkable
class Source(Protocol):
    """Read-only base protocol for all configuration sources."""

    @property
    def name(self) -> str:
        """Return a human-readable identifier for provenance and error reporting."""
        ...

    @property
    def profile(self) -> str | None:
        """Return the profile tag restricting this source, or None to always participate."""
        ...


@runtime_checkable
class SyncSource(Source, Protocol):
    """Configuration source that delivers data synchronously."""

    def fetch(self) -> Mapping[str, Any]:
        """Fetch and return config-path-shaped data synchronously."""
        ...


@runtime_checkable
class AsyncSource(Source, Protocol):
    """Configuration source that delivers data asynchronously."""

    async def fetch_async(self) -> Mapping[str, Any]:
        """Fetch and return config-path-shaped data asynchronously."""
        ...


@dataclass(frozen=True)
class RawBinding:
    """Raw CLI parameter paired with its value and optional ConfigBind marker (ADR 0027, 0049)."""

    name: str
    value: object
    bind: ConfigBind | None


@runtime_checkable
class BindingSource(Source, Protocol):
    """Source that yields raw external names and binding markers for schema-side path mapping (ADR 0049)."""

    def raw_bindings(self) -> Sequence[RawBinding]:
        """Return captured raw bindings awaiting resolver-side path mapping."""
        ...


@runtime_checkable
class AliasedSource(Source, Protocol):
    """Source exposing user-declared alias target paths for upfront schema validation (ADR 0048)."""

    @property
    def alias_targets(self) -> Sequence[str]:
        """Return dotted config paths targeted by source aliases."""
        ...


# Sources admitted by sync entry points: fetch() or binding sources, excluding async-only sources (ADR 0049, 0065).
SyncCapableSource: TypeAlias = SyncSource | BindingSource
