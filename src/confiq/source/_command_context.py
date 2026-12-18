"""Shared command-context protocol and eager snapshot helper for Click and Typer sources (ADR 0032, 0054, 0058)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol
from typing import cast
from typing import get_args
from typing import get_origin
from typing import get_type_hints

from typing_extensions import Annotated

from confiq._cli import ConfigBind
from confiq.source._source import RawBinding


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence


_DEFAULT_PARAMETER_SOURCE_NAMES = frozenset({"DEFAULT", "DEFAULT_MAP"})
NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE = (
    "{framework}Source must be constructed inside an active {framework} command "
    "invocation; no active context was found."
)


class _ParameterLike(Protocol):
    """The parameter surface capture needs: a name."""

    @property
    def name(self) -> str | None: ...


class _ParameterSourceLike(Protocol):
    """The parameter-source surface capture needs: the enum member's name."""

    @property
    def name(self) -> str: ...


class _CommandLike(Protocol):
    """The command surface capture needs: its declared parameters and its callback."""

    @property
    def params(self) -> Sequence[_ParameterLike]: ...

    @property
    def callback(self) -> Callable[..., Any] | None: ...


class CommandContext(Protocol):
    """The invocation-context surface capture needs, satisfied by both real and vendored Click.

    Typer >= 0.26 vendors its own Click fork, whose Context is structurally identical here but is
    not a click.Context subclass; capture is written against this shape rather than either class
    (ADR 0054, 0058).
    """

    @property
    def params(self) -> Mapping[str, object]: ...

    @property
    def command(self) -> _CommandLike: ...

    def get_parameter_source(self, name: str) -> _ParameterSourceLike | None: ...


def capture_bindings(context: CommandContext) -> tuple[RawBinding, ...]:
    """Snapshot every explicitly-set parameter of the command as a RawBinding (ADR 0027, 0032, 0058)."""
    callback_binds = _callback_binds(context.command.callback)
    bindings: list[RawBinding] = []
    for param in context.command.params:
        name = param.name
        if name is None:
            continue
        parameter_source = context.get_parameter_source(name)
        if parameter_source is None or parameter_source.name in _DEFAULT_PARAMETER_SOURCE_NAMES:
            continue
        value: object = context.params.get(name)
        bindings.append(RawBinding(name, value, callback_binds.get(name)))
    return tuple(bindings)


def _callback_binds(callback: Callable[..., Any] | None) -> dict[str, ConfigBind]:
    """Extract each parameter's ConfigBind from the command callback's annotations (ADR 0027).

    Degrades to no binds (convention for all) when there is no callback or its annotations cannot
    be resolved, so an unresolved forward reference never blocks a plain CLI.
    """
    if callback is None:
        return {}
    try:
        hints: dict[str, object] = get_type_hints(callback, include_extras=True)
    except Exception:  # noqa: BLE001  # unresolved annotation degrades to convention, never blocks
        return {}
    binds: dict[str, ConfigBind] = {}
    for name, hint in hints.items():
        bind = _config_bind_in(hint)
        if bind is not None:
            binds[name] = bind
    return binds


def _config_bind_in(hint: object) -> ConfigBind | None:
    """Return the ConfigBind in an Annotated hint's extras, or None."""
    if get_origin(hint) is Annotated:
        extras = cast("tuple[object, ...]", get_args(hint)[1:])
        for extra in extras:
            if isinstance(extra, ConfigBind):
                return extra
    return None
