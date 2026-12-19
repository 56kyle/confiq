"""ClickSource: eager snapshot binding source for Click commands (ADR 0032, 0058)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from confiq._imports import import_optional
from confiq.source._command_context import NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE
from confiq.source._command_context import capture_bindings
from confiq.source._command_context import validate_command_context


if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

    from confiq.source._command_context import CommandContext
    from confiq.source._source import RawBinding


_CURRENT_CONTEXT_ATTRIBUTE: str = "get_current_context"


class ClickSource:
    """Binding source capturing explicitly-set Click parameters at construction (ADR 0032, 0058)."""

    def __init__(self, *, profile: str | None = None, context: CommandContext | None = None) -> None:
        """Snapshot explicitly-set parameters from *context* or the active Click invocation.

        Raises ImportError if confiq[click] is missing and RuntimeError if no Click invocation
        is active when *context* is omitted.
        """
        click_module: ModuleType = import_optional("click", extra="click")
        active_context: CommandContext = (
            _current_click_context(click_module) if context is None else context
        )
        self._bindings: tuple[RawBinding, ...] = capture_bindings(active_context)
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return "cli:click"

    def raw_bindings(self) -> Sequence[RawBinding]:
        """Return the immutable snapshot of captured Click parameter bindings."""
        return self._bindings


def _current_click_context(click_module: ModuleType) -> CommandContext:
    """Return the active Click context, or raise RuntimeError outside a command invocation."""
    get_current_context: object = getattr(click_module, _CURRENT_CONTEXT_ATTRIBUTE, None)
    if not callable(get_current_context):
        raise RuntimeError(NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Click"))
    try:
        raw_context: object = get_current_context()
    except RuntimeError as error:
        raise RuntimeError(NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Click")) from error
    return validate_command_context(raw_context, framework="Click")
