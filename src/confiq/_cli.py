"""CLI parameter path routing marker (design.md §10.2, ADR 0027, 0058)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigBind:
    """Maps a CLI parameter to a dotted config path, or opts it out (design.md §10.2, ADR 0027).

    Usage::

        log_level: Annotated[str | None, typer.Option(), ConfigBind("logging.level")] = None

    When the parameter name and config path match by convention (e.g. ``database_host``
    ↔ ``database.host``), no ConfigBind is needed.

    ``ConfigBind(None)`` is a meaningful opt-out: a CLI parameter whose name coincidentally
    matches a schema path is treated as a plain flag, not config, and never participates in
    the merge.
    """

    path: str | None
