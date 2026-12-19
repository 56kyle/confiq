"""Shared command-context protocol and eager snapshot helper for Click and Typer (ADR 0032, 0054, 0058)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Annotated
from typing import Any
from typing import get_args
from typing import get_origin
from typing import get_type_hints

from typing_extensions import Protocol
from typing_extensions import runtime_checkable

from confiq._cli import ConfigBind
from confiq._paths import is_object_mapping
from confiq.exceptions import SchemaError
from confiq.source._source import RawBinding


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence


_DEFAULT_PARAMETER_SOURCE_NAMES: frozenset[str] = frozenset({"DEFAULT", "DEFAULT_MAP"})
NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE: str = (
    "{framework}Source must be constructed inside an active {framework} command "
    "invocation; no active context was found."
)


class _ParameterLike(Protocol):
    """Parameter surface needed by snapshot capture."""

    @property
    def name(self) -> str | None: ...


class _ParameterSourceLike(Protocol):
    """Parameter-source surface exposing the enum member name."""

    @property
    def name(self) -> str: ...


class _CommandLike(Protocol):
    """Command surface exposing declared parameters and callback."""

    @property
    def params(self) -> Sequence[_ParameterLike]: ...

    @property
    def callback(self) -> Callable[..., Any] | None: ...


@runtime_checkable
class CommandContext(Protocol):
    """Invocation-context protocol satisfied by both Click and Typer's vendored Click (ADR 0054, 0058)."""

    @property
    def params(self) -> Mapping[str, object]: ...

    @property
    def command(self) -> _CommandLike: ...

    def get_parameter_source(self, name: str) -> _ParameterSourceLike | None: ...


def validate_command_context(context: object, *, framework: str) -> CommandContext:
    """Verify *context* satisfies CommandContext at the CLI boundary, raising RuntimeError otherwise."""
    params: object = getattr(context, "params", None)
    if not isinstance(context, CommandContext) or not is_object_mapping(params):
        raise RuntimeError(
            f"{framework}Source received an incompatible context object of type {type(context).__name__}; "
            + "expected an active CommandContext.",
        )
    return context


def capture_bindings(context: CommandContext) -> tuple[RawBinding, ...]:
    """Snapshot every explicitly-set parameter of *context* as an immutable RawBinding tuple (ADR 0027, 0032)."""
    callback_binds: dict[str, ConfigBind] = _callback_binds(context.command.callback)
    bindings: list[RawBinding] = []
    for parameter in context.command.params:
        name: str | None = parameter.name
        if name is None:
            continue
        parameter_source: _ParameterSourceLike | None = context.get_parameter_source(name)
        if parameter_source is None or parameter_source.name in _DEFAULT_PARAMETER_SOURCE_NAMES:
            continue
        value: object = context.params.get(name)
        bindings.append(RawBinding(name, value, callback_binds.get(name)))
    return tuple(bindings)


def _callback_binds(callback: Callable[..., Any] | None) -> dict[str, ConfigBind]:
    """Extract ConfigBind markers from *callback* annotations, degrading to empty on resolution errors (ADR 0027)."""
    if callback is None:
        return {}
    try:
        hints: dict[str, object] = get_type_hints(callback, include_extras=True)
    except Exception:  # noqa: BLE001  # unresolved annotation degrades to convention, never blocks CLI
        return {}
    binds: dict[str, ConfigBind] = {}
    for name, hint in hints.items():
        bind: ConfigBind | None = _config_bind_in(hint, parameter_name=name)
        if bind is not None:
            binds[name] = bind
    return binds


def _config_bind_in(hint: object, *, parameter_name: str | None = None) -> ConfigBind | None:
    """Return the sole ConfigBind extra in an Annotated *hint*, or None; raise SchemaError on duplicates."""
    if get_origin(hint) is not Annotated:
        return None
    args: tuple[object, ...] = get_args(hint)
    matches: list[ConfigBind] = [extra for extra in args[1:] if isinstance(extra, ConfigBind)]
    if len(matches) > 1:
        subject: str = f"CLI parameter {parameter_name!r}" if parameter_name is not None else "CLI parameter"
        raise SchemaError(f"{subject} declares multiple ConfigBind markers; declare at most one.")
    return matches[0] if matches else None
