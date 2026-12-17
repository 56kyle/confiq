"""ClickSource: reads explicitly-set Click parameters as raw bindings (design_d §10.3, ADR 0027, 0058)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

from confiq._imports import import_optional
from confiq.source._base_source import BaseSource
from confiq.source._command_context import NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE
from confiq.source._command_context import capture_bindings


if TYPE_CHECKING:
    from collections.abc import Sequence

    from confiq.source._command_context import CommandContext
    from confiq.source._source import RawBinding


class ClickSource(BaseSource):
    """Reads explicitly-set Click parameters from the active Context as an eager snapshot (ADR 0032, 0058).

    A binding source (ADR 0027, 0049): it surfaces raw parameter names + ConfigBind markers via
    raw_bindings(), which the resolver maps to config paths against the schema path table. Only
    parameters the user explicitly set participate, detected via Context.get_parameter_source().
    The snapshot is captured at construction — no Context reference survives __init__ — so binding
    replays deterministically.

    Requires click (confiq[click]).
    """

    def __init__(self, *, profile: str | None = None, context: CommandContext | None = None) -> None:
        """Capture the explicitly-set parameters of the active Click command as immutable RawBindings.

        Raises ImportError if confiq[click] is missing, and RuntimeError if ambient acquisition
        finds no active Click command invocation. Passing context= bypasses ambient acquisition
        and snapshots that context directly without retaining a reference (ADR 0032, 0058).
        """
        click = import_optional("click", extra="click")
        if context is None:
            try:
                context = cast("CommandContext", click.get_current_context())  # pyright: ignore[reportAny]  # optional-dep module attr is Any
            except RuntimeError as error:
                raise RuntimeError(NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Click")) from error
        self._bindings: tuple[RawBinding, ...] = capture_bindings(context)
        self.profile = profile

    @property
    def name(self) -> str:
        return "cli:click"

    def raw_bindings(self) -> Sequence[RawBinding]:
        return self._bindings
