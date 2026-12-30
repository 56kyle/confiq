"""Shared command-context protocol and eager snapshot helper for Click and Typer (ADR 0032, 0054, 0058)."""

from __future__ import annotations

import logging
from types import SimpleNamespace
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
from confiq._paths import is_str_dict
from confiq.exceptions import SchemaError
from confiq.source._source import RawBinding


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence


_LOGGER: logging.Logger = logging.getLogger(__name__)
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
    """Snapshot explicitly-set parameters across *context* and its parent chain root-to-leaf (ADR 0027, 0032)."""
    bindings: list[RawBinding] = []
    for frame in _context_chain(context):
        bindings.extend(_capture_frame_bindings(frame))
    return tuple(bindings)


def _context_chain(context: CommandContext) -> list[CommandContext]:
    """Collect *context* and its enclosing CommandContext parents in root-to-leaf precedence order."""
    frames: list[CommandContext] = []
    seen: set[int] = set()
    current: CommandContext | None = context
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        frames.append(current)
        parent: object = getattr(current, "parent", None)
        current = (
            parent
            if isinstance(parent, CommandContext) and is_object_mapping(getattr(parent, "params", None))
            else None
        )
    frames.reverse()
    return frames


def _capture_frame_bindings(context: CommandContext) -> list[RawBinding]:
    """Snapshot every explicitly-set parameter on one CommandContext frame."""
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
    return bindings


def _callback_binds(callback: Callable[..., Any] | None) -> dict[str, ConfigBind]:
    """Extract ConfigBind markers from *callback* annotations, resolving per-parameter on partial failure (ADR 0027)."""
    if callback is None:
        return {}
    hints: Mapping[str, object] = _resolve_callback_hints(callback)
    binds: dict[str, ConfigBind] = {}
    for name, hint in hints.items():
        bind: ConfigBind | None = _config_bind_in(hint, parameter_name=name)
        if bind is not None:
            binds[name] = bind
    return binds


def _resolve_callback_hints(callback: Callable[..., Any]) -> Mapping[str, object]:
    """Resolve *callback* type hints with Annotated extras, tolerating individual unresolvable siblings."""
    try:
        return get_type_hints(callback, include_extras=True)
    except Exception as error:  # noqa: BLE001  # fall back to per-parameter resolution when a sibling annotation is TYPE_CHECKING-only
        _LOGGER.debug("Falling back to per-parameter annotation resolution for %r: %s", callback, error)
    unwrapped: object = _unwrap_callback(callback)
    raw_annotations: object = getattr(unwrapped, "__annotations__", None)
    if not is_object_mapping(raw_annotations):
        return {}
    raw_globals: object = getattr(unwrapped, "__globals__", None)
    globalns: dict[str, Any] | None = raw_globals if is_str_dict(raw_globals) else None
    resolved: dict[str, object] = {}
    for name, annotation in raw_annotations.items():
        if not isinstance(name, str) or name == "return":
            continue
        resolved_hint: object | None = _resolve_single_annotation(name, annotation, globalns)
        if resolved_hint is not None:
            resolved[name] = resolved_hint
    return resolved


def _unwrap_callback(callback: object) -> object:
    """Follow ``__wrapped__`` attributes on *callback* safely with cycle protection."""
    current: object = callback
    seen: set[int] = set()
    while id(current) not in seen:
        seen.add(id(current))
        wrapped: object = getattr(current, "__wrapped__", None)
        if wrapped is None:
            return current
        current = wrapped
    return current


def _resolve_single_annotation(
    name: str,
    annotation: object,
    globalns: dict[str, Any] | None,
) -> object | None:
    """Resolve one parameter annotation, returning None if it cannot be evaluated at runtime."""
    if not isinstance(annotation, str):
        return annotation
    stub: SimpleNamespace = SimpleNamespace(__annotations__={name: annotation})
    try:
        single: dict[str, object] = get_type_hints(stub, globalns=globalns, include_extras=True)
    except Exception as error:  # noqa: BLE001  # skip unresolvable parameter annotation without dropping valid siblings
        _LOGGER.debug("Skipping unresolvable annotation for CLI parameter %r: %s", name, error)
        return None
    return single.get(name)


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
