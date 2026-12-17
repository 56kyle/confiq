"""TyperSource: reads explicitly-set Typer parameters as raw bindings (design_d §10.3, ADR 0054, 0058)."""

from __future__ import annotations

import enum
import importlib
from typing import TYPE_CHECKING
from typing import ClassVar
from typing import cast

from confiq._imports import import_optional
from confiq.source._base_source import BaseSource
from confiq.source._command_context import NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE
from confiq.source._command_context import capture_bindings


if TYPE_CHECKING:
    from collections.abc import Sequence

    from confiq.source._command_context import CommandContext
    from confiq.source._source import RawBinding


_CURRENT_CONTEXT_ATTRIBUTE = "get_current_context"


class _ContextOutcome(enum.Enum):
    """A context-stack module that yielded no live context: absent entirely, or present but empty.

    ABSENT means fall through to the next provider; NO_CONTEXT means this provider is authoritative
    and empty, so acquisition stops rather than reaching a later stack (ADR 0054).
    """

    ABSENT = enum.auto()
    NO_CONTEXT = enum.auto()


class TyperSource(BaseSource):
    """Reads explicitly-set Typer parameters as raw bindings, decoupled from ClickSource (ADR 0054, 0058).

    Acquires the active Typer invocation context from Typer's vendored Click stack on typer >= 0.26
    (falling back to click.globals only when typer._click is absent on typer < 0.26), or snapshots
    an explicitly passed ``context=ctx`` directly with zero reliance on private Typer internals.
    Delegates snapshot extraction to the shared _command_context helper.

    Requires typer (confiq[typer]).
    """

    # typer>=0.26 vendors Click at the private, unstable typer._click; older typer pushes onto the
    # real click stack, so both are tried in that order (ADR 0054).
    _CONTEXT_STACK_MODULES: ClassVar[tuple[str, ...]] = ("typer._click.globals", "click.globals")

    def __init__(self, *, profile: str | None = None, context: CommandContext | None = None) -> None:
        """Capture the explicitly-set parameters of the active Typer command as immutable RawBindings.

        Raises ImportError if confiq[typer] is missing, and RuntimeError if ambient acquisition
        finds no active Typer command invocation. Passing context= bypasses ambient acquisition
        and snapshots that context directly without retaining a reference (ADR 0054, 0058).
        """
        _ = import_optional("typer", extra="typer")
        if context is None:
            context = _current_typer_context(self._CONTEXT_STACK_MODULES)
        self._bindings: tuple[RawBinding, ...] = capture_bindings(context)
        self.profile = profile

    @property
    def name(self) -> str:
        return "cli:typer"

    def raw_bindings(self) -> Sequence[RawBinding]:
        return self._bindings


def _current_typer_context(module_names: Sequence[str]) -> CommandContext:
    """Return the active context from the first present context-stack module, else raise RuntimeError.

    A present-but-empty module is authoritative: acquisition stops and raises rather than falling
    through to a later stack, so only an absent module advances to the next provider (ADR 0054).
    """
    for module_name in module_names:
        result = _context_from(module_name)
        if result is _ContextOutcome.ABSENT:
            continue
        if result is _ContextOutcome.NO_CONTEXT:
            break
        return result
    raise RuntimeError(NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Typer"))


def _context_from(module_name: str) -> CommandContext | _ContextOutcome:
    """Return the active context on a context-stack module, or the outcome tag when it yields none."""
    try:
        globals_module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if not _is_missing_module_itself(error, module_name):
            raise
        return _ContextOutcome.ABSENT
    get_current_context = getattr(globals_module, _CURRENT_CONTEXT_ATTRIBUTE, None)
    if get_current_context is None:
        return _ContextOutcome.NO_CONTEXT
    try:
        return cast("CommandContext", get_current_context())
    except RuntimeError:
        return _ContextOutcome.NO_CONTEXT


def _is_missing_module_itself(error: ModuleNotFoundError, module_name: str) -> bool:
    """Report whether the module we asked for is what was missing, rather than one of its imports.

    A missing typer._click.globals reports whichever link of typer, typer._click, typer._click.globals
    broke first, so any dotted prefix of the requested name counts as the module itself being absent.
    """
    missing = error.name
    if missing is None:
        return False
    return module_name == missing or module_name.startswith(f"{missing}.")
