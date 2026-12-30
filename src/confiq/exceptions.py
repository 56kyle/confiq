"""Error hierarchy and diagnostic context types for confiq (design.md §13)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Sequence


__all__: list[str] = [
    "AmbiguousBindingError",
    "AsyncRequiredError",
    "ConfigValidationError",
    "ConfiqError",
    "ErrorContext",
    "IntermediateBindTargetError",
    "MissingConfigError",
    "SchemaError",
    "SourceError",
    "SourceNotFoundError",
    "UnboundConfigError",
    "UnknownBindTargetError",
]


class ConfiqError(Exception):
    """Base exception for all runtime configuration errors raised by confiq (design.md §13)."""


class AsyncRequiredError(ConfiqError):
    """Raised when a synchronous entry point encounters an async source or subscriber (ADR 0066)."""


class UnboundConfigError(AttributeError, ConfiqError):  # pyright: ignore[reportUnsafeMultipleInheritance]  # diamond over shared BaseException; ConfiqError defines no __init__/__new__
    """Raised on dereference of an unbound LazyConfig proxy (design.md §8.4, ADR 0065).

    Inherits from both AttributeError (preserving ``hasattr()`` and ``getattr(..., default)``
    safety on an unbound module-level proxy) and ConfiqError (keeping all runtime errors
    under confiq's exception hierarchy).
    """


class SourceError(ConfiqError):
    """A configuration source failed to fetch or decode its backing input (design.md §5.7, §13)."""

    def __init__(self, source_name: str, message: str) -> None:
        self.source_name: str = source_name
        super().__init__(f"{source_name}: {message}")


class SourceNotFoundError(SourceError):
    """A required source's backing input is absent, distinct from malformed content (ADR 0040)."""


class SchemaError(ConfiqError):
    """A schema is unclaimed by any adapter, misconfigured, or violates a binding or frozen contract."""


class AmbiguousBindingError(SchemaError):
    """A CLI parameter name matches more than one config-path leaf by convention (ADR 0027)."""

    def __init__(self, parameter: str, candidates: tuple[str, ...]) -> None:
        self.parameter: str = parameter
        self.candidates: tuple[str, ...] = candidates
        rendered_candidates: str = ", ".join(candidates)
        super().__init__(
            f"CLI parameter {parameter!r} is ambiguous: its name matches config paths "
            + f"{rendered_candidates}. Disambiguate with ConfigBind('dotted.path').",
        )


class UnknownBindTargetError(SchemaError):
    """A declared bind or alias target names no field in the schema path table (ADR 0027, 0048)."""

    def __init__(self, target: str, *, hint: str | None = None) -> None:
        self.target: str = target
        self.hint: str | None = hint
        suffix: str = f" {hint}" if hint else ""
        super().__init__(
            f"config path {target!r} is not a field in the schema; it must name a leaf in the schema path table.{suffix}",
        )


class IntermediateBindTargetError(SchemaError):
    """A declared bind or alias target names an intermediate node rather than a leaf (ADR 0027, 0048)."""

    def __init__(self, target: str) -> None:
        self.target: str = target
        super().__init__(
            f"config path {target!r} binds to an intermediate node, not a leaf; bind a scalar leaf path.",
        )


def join_error_location(location: Sequence[str | int]) -> str:
    """Join a Pydantic error location sequence into a dotted field path (ADR 0029)."""
    return ".".join(str(segment) for segment in location)


@dataclass(frozen=True)
class ErrorContext:
    """Field path, winning source names, and safe diagnostic message for one failure (ADR 0025, 0029)."""

    field_path: str
    sources: Sequence[str]
    message: str = ""

    def __post_init__(self) -> None:
        """Coerce sources to a tuple so the frozen instance holds no mutable container."""
        object.__setattr__(self, "sources", tuple(self.sources))


def _render_context(context: ErrorContext) -> str:
    """Format one diagnostic context as ``<location>[ (from <sources>)][: <message>]``."""
    location: str = context.field_path or "<root>"
    origin: str = f" (from {', '.join(context.sources)})" if context.sources else ""
    detail: str = f": {context.message}" if context.message else ""
    return f"{location}{origin}{detail}"


def _render_contexts(contexts: tuple[ErrorContext, ...]) -> str:
    """Format diagnostic contexts into a single semicolon-separated summary."""
    return "; ".join(_render_context(context) for context in contexts)


class _AggregateError(ConfiqError):
    """Base error holding one or more ErrorContext diagnostics (ADR 0029)."""

    def __init__(self, contexts: Sequence[ErrorContext]) -> None:
        coerced: tuple[ErrorContext, ...] = tuple(contexts)
        if not coerced:
            raise ValueError(f"{type(self).__name__} requires at least one context")
        self._contexts: tuple[ErrorContext, ...] = coerced
        super().__init__(_render_contexts(coerced))

    @property
    def contexts(self) -> tuple[ErrorContext, ...]:
        """Return every diagnostic context collected for this failure."""
        return self._contexts

    @property
    def field_path(self) -> str:
        """Return the first failing field path for single-error convenience."""
        return self._contexts[0].field_path

    @property
    def sources(self) -> tuple[str, ...]:
        """Return the winning source names for the first failing field."""
        return tuple(self._contexts[0].sources)


class MissingConfigError(_AggregateError):
    """Every field error in the failed load was a missing-field error (ADR 0029).

    Raises ValueError if constructed with zero contexts.
    """


class ConfigValidationError(_AggregateError):
    """Validation or coercion failed; carries every failure from the load (ADR 0029).

    Raises ValueError if constructed with zero contexts.
    """

    def __init__(
        self,
        contexts: Sequence[ErrorContext],
        *,
        original: Exception | None = None,
    ) -> None:
        self.original: Exception | None = original
        super().__init__(contexts)
