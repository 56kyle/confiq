"""Per-field configuration metadata attached via typing.Annotated."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class ConfigField:
    """Per-field configuration metadata carried in Annotated extras (ADR 0048, 0055)."""

    parser: Callable[[str], object] | None = None
