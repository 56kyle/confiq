"""Unit tests pinning context-stack acquisition and sibling decoupling for ClickSource and TyperSource (ADR 0054, 0058)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from typing import ClassVar
from typing import cast

import click
import pytest
from click.testing import CliRunner

from confiq.source._click import ClickSource
from confiq.source._command_context import NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE
from confiq.source._typer import TyperSource
from confiq.source._typer import _context_from
from confiq.source._typer import _ContextOutcome
from confiq.source._typer import _current_typer_context


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from confiq.source._command_context import CommandContext
    from confiq.source._source import RawBinding


_REAL_CLICK_MODULE = "click.globals"
_VENDORED_TYPER_CLICK_MODULE = "typer._click.globals"
_MISSING_MODULE = "confiq_no_such_vendored_click.globals"
_MODULE_WITHOUT_CURRENT_CONTEXT = "json"
_FALLBACK_MODULES = (_MISSING_MODULE, _REAL_CLICK_MODULE)
_COMMAND_NAME = "cmd"
_OPTION_FLAG = "--db-port"
_OPTION_NAME = "db_port"
_OPTION_VALUE = "8080"
_EXPLICIT_PARAMETER_SOURCE = "COMMANDLINE"


class _DuckParam:
    """A minimal real parameter satisfying the private capture surface."""

    def __init__(self, name: str) -> None:
        self.name: str = name


class _DuckParameterSource:
    """A minimal real parameter-source carrying only the enum member's name."""

    def __init__(self, name: str) -> None:
        self.name: str = name


class _DuckCommand:
    """A minimal real command exposing its parameters and a null callback."""

    def __init__(self, params: Sequence[_DuckParam]) -> None:
        self.params: Sequence[_DuckParam] = params
        self.callback: Callable[..., object] | None = None


class _DuckContext:
    """A minimal real object satisfying CommandContext, for pinning context= without a live command."""

    def __init__(self, params: Mapping[str, object]) -> None:
        self.params: Mapping[str, object] = params
        self.command: _DuckCommand = _DuckCommand([_DuckParam(name) for name in params])

    def get_parameter_source(self, name: str) -> _DuckParameterSource | None:  # noqa: ARG002
        return _DuckParameterSource(_EXPLICIT_PARAMETER_SOURCE)


class _FallbackTyperSource(TyperSource):
    """A TyperSource subclass whose first context-stack module is absent, mirroring typer<0.26's fallback."""

    _CONTEXT_STACK_MODULES: ClassVar[tuple[str, ...]] = _FALLBACK_MODULES


def test_typer_source_is_not_a_click_source_subclass() -> None:
    assert not issubclass(TyperSource, ClickSource)


def test__context_from_with_missing_module_returns_absent() -> None:
    assert _context_from(_MISSING_MODULE) is _ContextOutcome.ABSENT


def test__context_from_with_module_lacking_get_current_context_returns_no_context() -> None:
    assert _context_from(_MODULE_WITHOUT_CURRENT_CONTEXT) is _ContextOutcome.NO_CONTEXT


def test__context_from_with_no_active_invocation_returns_no_context() -> None:
    assert _context_from(_REAL_CLICK_MODULE) is _ContextOutcome.NO_CONTEXT


def test__context_from_with_live_invocation_returns_the_active_context() -> None:
    captured: dict[str, CommandContext | _ContextOutcome] = {}

    @click.command(_COMMAND_NAME)
    @click.option(_OPTION_FLAG)
    def cmd(db_port: str) -> None:
        captured["context"] = _context_from(_REAL_CLICK_MODULE)

    result = CliRunner().invoke(cmd, [_OPTION_FLAG, _OPTION_VALUE])

    assert result.exit_code == 0, result.output
    context = captured["context"]
    assert not isinstance(context, _ContextOutcome)
    assert context.params[_OPTION_NAME] == _OPTION_VALUE


def test__current_typer_context_with_unavailable_first_module_falls_through() -> None:
    captured: dict[str, CommandContext] = {}

    @click.command(_COMMAND_NAME)
    @click.option(_OPTION_FLAG)
    def cmd(db_port: str) -> None:
        captured["context"] = _current_typer_context(_FALLBACK_MODULES)

    result = CliRunner().invoke(cmd, [_OPTION_FLAG, _OPTION_VALUE])

    assert result.exit_code == 0, result.output
    assert captured["context"].params[_OPTION_NAME] == _OPTION_VALUE


def test__current_typer_context_with_present_but_empty_first_module_stops_before_a_live_module() -> None:
    """A present-but-empty FIRST module is authoritative: acquisition raises without consulting a later live module.

    The `json` module is present but exposes no `get_current_context` (_ContextOutcome.NO_CONTEXT),
    while `click.globals` is genuinely live inside this invocation and WOULD yield the active
    context if reached. The branded raise proves it was never consulted (ADR 0054).
    """
    modules = (_MODULE_WITHOUT_CURRENT_CONTEXT, _REAL_CLICK_MODULE)
    expected = NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Typer")
    captured: dict[str, RuntimeError] = {}

    @click.command(_COMMAND_NAME)
    @click.option(_OPTION_FLAG)
    def cmd(db_port: str) -> None:
        with pytest.raises(RuntimeError, match=re.escape(expected)) as raised:
            _current_typer_context(modules)
        captured["error"] = raised.value

    result = CliRunner().invoke(cmd, [_OPTION_FLAG, _OPTION_VALUE])

    assert result.exit_code == 0, result.output
    assert isinstance(captured["error"], RuntimeError)


def test__current_typer_context_with_all_modules_exhausted_raises_branded_runtime_error() -> None:
    expected = NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Typer")

    with pytest.raises(RuntimeError, match=re.escape(expected)):
        _current_typer_context(_FALLBACK_MODULES)


def test_typer_source_with_unavailable_first_module_still_captures_bindings() -> None:
    captured: dict[str, TyperSource] = {}

    @click.command(_COMMAND_NAME)
    @click.option(_OPTION_FLAG)
    def cmd(db_port: str) -> None:
        captured["source"] = _FallbackTyperSource()

    result = CliRunner().invoke(cmd, [_OPTION_FLAG, _OPTION_VALUE])

    assert result.exit_code == 0, result.output
    bindings = captured["source"].raw_bindings()
    assert [(binding.name, binding.value) for binding in bindings] == [(_OPTION_NAME, _OPTION_VALUE)]


def test_typer_source_prefers_the_vendored_context_stack_over_real_click() -> None:
    """The literal order IS the fix (ADR 0054): under typer>=0.26 only the vendored stack is live.

    Asserted literally rather than behaviourally on purpose — the private module path and its
    precedence are the contract, so a reorder or a "cleanup" of the private coupling must fail loudly.
    """
    assert TyperSource._CONTEXT_STACK_MODULES == (_VENDORED_TYPER_CLICK_MODULE, _REAL_CLICK_MODULE)


def _binding_pairs(bindings: Sequence[RawBinding]) -> list[tuple[str, object]]:
    return [(binding.name, binding.value) for binding in bindings]


def test_click_source_with_explicit_context_matches_ambient_acquisition() -> None:
    captured: dict[str, object] = {}

    @click.command(_COMMAND_NAME)
    @click.option(_OPTION_FLAG)
    def cmd(db_port: str) -> None:
        captured["context"] = click.get_current_context()
        captured["ambient"] = ClickSource()

    result = CliRunner().invoke(cmd, [_OPTION_FLAG, _OPTION_VALUE])

    assert result.exit_code == 0, result.output
    context = cast("CommandContext", captured["context"])
    ambient = cast("ClickSource", captured["ambient"])
    source = ClickSource(context=context)

    assert _binding_pairs(source.raw_bindings()) == [(_OPTION_NAME, _OPTION_VALUE)]
    assert _binding_pairs(source.raw_bindings()) == _binding_pairs(ambient.raw_bindings())


def test_click_source_with_explicit_context_works_outside_any_active_command() -> None:
    context = _DuckContext(params={_OPTION_NAME: _OPTION_VALUE})

    source = ClickSource(context=context)

    assert _binding_pairs(source.raw_bindings()) == [(_OPTION_NAME, _OPTION_VALUE)]


def test_typer_source_with_explicit_context_works_outside_any_active_command() -> None:
    context = _DuckContext(params={_OPTION_NAME: _OPTION_VALUE})

    source = TyperSource(context=context)

    assert source.name == "cli:typer"
    assert _binding_pairs(source.raw_bindings()) == [(_OPTION_NAME, _OPTION_VALUE)]


def test_command_context_is_exported_from_the_public_namespace() -> None:
    from confiq import CommandContext as PublicCommandContext
    from confiq.source._command_context import CommandContext as InternalCommandContext

    assert PublicCommandContext is InternalCommandContext
