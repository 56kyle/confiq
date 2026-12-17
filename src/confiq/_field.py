"""Module defining per-field configuration metadata."""

from dataclasses import dataclass
from typing import Any
from typing import Callable


@dataclass(frozen=True)
class ConfigField:
    """Data structure tracking per-field configuration metadata (ADR 0048, 0055)."""

    parser: Callable[[str], Any] | None = None
