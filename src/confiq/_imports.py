"""Optional-dependency import choke point for confiq extras."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from types import ModuleType


def import_optional(module_name: str, *, extra: str) -> ModuleType:
    """Import an optional dependency module, or raise ImportError naming the required extra.

    Deliberately raises stdlib ImportError rather than SourceError because a missing extra
    is an install-time programmer error (ADR 0006).
    """
    try:
        return importlib.import_module(module_name)
    except ImportError as error:
        raise ImportError(
            f"confiq requires the '{extra}' extra for this feature: pip install confiq[{extra}]",
        ) from error
