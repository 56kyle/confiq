"""CLI parameter path routing marker (design.md §10.2, ADR 0027, 0058)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigBind:
    """Explicit CLI parameter to dotted config-path mapping, or opt-out marker (ADR 0027).

    Usage::

        log_level: Annotated[str | None, typer.Option(), ConfigBind("logging.level")] = None

    When the parameter name matches the config path by convention (``database_host`` to
    ``database.host``), omit ConfigBind. Use ``ConfigBind(None)`` to opt a parameter out
    so it never enters configuration resolution.
    """

    path: str | None
