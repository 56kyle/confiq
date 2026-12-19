"""Argparse binding source (design.md §10.3, ADR 0027)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from confiq._cli import ConfigBind
from confiq.source._source import RawBinding


if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping
    from collections.abc import Sequence


class ArgparseSource:
    """Binding source capturing explicitly-set arguments from an argparse.Namespace (ADR 0027, 0049)."""

    def __init__(
        self,
        namespace: argparse.Namespace,
        parser: argparse.ArgumentParser | None = None,
        bind_map: Mapping[str, str] | None = None,
        *,
        profile: str | None = None,
    ) -> None:
        self._bindings: tuple[RawBinding, ...] = _argparse_bindings(namespace, parser, bind_map or {})
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return "cli:argparse"

    def raw_bindings(self) -> Sequence[RawBinding]:
        """Return the immutable snapshot of captured argument bindings."""
        return self._bindings


def _argparse_bindings(
    namespace: argparse.Namespace,
    parser: argparse.ArgumentParser | None,
    bind_map: Mapping[str, str],
) -> tuple[RawBinding, ...]:
    """Snapshot each explicitly-set namespace argument as a RawBinding (ADR 0027)."""
    values: dict[str, object] = vars(namespace)
    bindings: list[RawBinding] = []
    for name, value in values.items():
        if parser is not None:
            default: object = parser.get_default(name)  # pyright: ignore[reportAny]  # argparse get_default is Any
            if value == default:
                continue
        marker: ConfigBind | None = ConfigBind(bind_map[name]) if name in bind_map else None
        bindings.append(RawBinding(name, value, marker))
    return tuple(bindings)
