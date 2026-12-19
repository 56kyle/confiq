"""TyperSource: eager snapshot binding source for Typer commands (ADR 0054, 0058)."""

from __future__ import annotations

import enum
import importlib
from typing import TYPE_CHECKING
from typing import ClassVar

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


class _ContextOutcome(enum.Enum):
    """Outcome when a context-stack module yields no active context (ADR 0054).

    ABSENT advances to the next provider module; NO_CONTEXT stops acquisition because the
    authoritative stack is present and empty.
    """

    ABSENT = enum.auto()
    NO_CONTEXT = enum.auto()


class TyperSource:
    """Binding source capturing explicitly-set Typer parameters at construction (ADR 0054, 0058)."""

    # typer>=0.26 vendors Click at the private typer._click; older typer pushes onto click.globals (ADR 0054).
    _CONTEXT_STACK_MODULES: ClassVar[tuple[str, ...]] = ("typer._click.globals", "click.globals")

    def __init__(self, *, profile: str | None = None, context: CommandContext | None = None) -> None:
        """Snapshot explicitly-set parameters from *context* or the active Typer invocation.

        Raises ImportError if confiq[typer] is missing and RuntimeError if no Typer invocation
        is active when *context* is omitted.
        """
        _ = import_optional("typer", extra="typer")
        active_context: CommandContext = (
            _current_typer_context(self._CONTEXT_STACK_MODULES) if context is None else context
        )
        self._bindings: tuple[RawBinding, ...] = capture_bindings(active_context)
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return "cli:typer"

    def raw_bindings(self) -> Sequence[RawBinding]:
        """Return the immutable snapshot of captured Typer parameter bindings."""
        return self._bindings


def _current_typer_context(module_names: Sequence[str]) -> CommandContext:
    """Return the active context from the first present context-stack module, or raise RuntimeError (ADR 0054)."""
    for module_name in module_names:
        outcome: CommandContext | _ContextOutcome = _context_from(module_name)
        if outcome is _ContextOutcome.ABSENT:
            continue
        if outcome is _ContextOutcome.NO_CONTEXT:
            break
        return outcome
    raise RuntimeError(NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Typer"))


def _context_from(module_name: str) -> CommandContext | _ContextOutcome:
    """Read the active context from *module_name*, or return an outcome tag when none is available."""
    try:
        globals_module: ModuleType = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if not _is_missing_module_itself(error, module_name):
            raise
        return _ContextOutcome.ABSENT
    get_current_context: object = getattr(globals_module, _CURRENT_CONTEXT_ATTRIBUTE, None)
    if not callable(get_current_context):
        return _ContextOutcome.NO_CONTEXT
    try:
        raw_context: object = get_current_context()
    except RuntimeError:
        return _ContextOutcome.NO_CONTEXT
    return validate_command_context(raw_context, framework="Typer")


def _is_missing_module_itself(error: ModuleNotFoundError, module_name: str) -> bool:
    """Report whether *error* indicates *module_name* (or a parent package) is absent rather than a nested import."""
    missing: str | None = error.name
    if missing is None:
        return False
    return module_name == missing or module_name.startswith(f"{missing}.")
