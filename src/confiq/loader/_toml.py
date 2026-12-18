"""Module defining a TOML loader for configuration data."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING
from typing import Any

from confiq._imports import import_optional
from confiq.loader._loader import ensure_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType


class TomlLoader:
    """Parses TOML bytes using stdlib tomllib (Python 3.11+) or tomli (confiq[toml]).

    On Python < 3.11, raises ImportError with install instructions if tomli
    is absent.
    """

    suffixes: frozenset[str] = frozenset({".toml"})

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse TOML bytes, treating empty input as an empty mapping.

        Lets the decoder's error surface for the source to wrap; refuses a
        non-mapping top level.
        """
        text: str = raw.decode("utf-8")
        if not text.strip():
            return {}
        module = _load_toml_module()
        return ensure_mapping(module.loads(text))  # pyright: ignore[reportAny]  # optional-dep module attr is Any


def _load_toml_module() -> ModuleType:
    """Return stdlib tomllib (Python 3.11+) or tomli (confiq[toml] on Python 3.10)."""
    try:
        return importlib.import_module("tomllib")
    except ModuleNotFoundError:
        return import_optional("tomli", extra="toml")
