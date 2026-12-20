"""TOML configuration loader using stdlib tomllib (3.11+) or tomli (3.10)."""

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
    """TOML bytes loader using stdlib tomllib on Python 3.11+ or tomli (confiq[toml]) on 3.10."""

    suffixes: frozenset[str] = frozenset({".toml"})

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse TOML bytes, returning an empty mapping for blank input.

        Raises ImportError on Python 3.10 when tomli is absent, propagates decoder errors for
        malformed TOML, and raises ValueError for non-mapping top levels.
        """
        text: str = raw.decode("utf-8")
        if not text.strip():
            return {}
        toml_module: ModuleType = _load_toml_module()
        decoded: object = toml_module.loads(text)  # pyright: ignore[reportAny]  # dynamic module attr is Any
        return ensure_mapping(decoded)


def _load_toml_module() -> ModuleType:
    """Import stdlib tomllib when available, else fall back to optional tomli (confiq[toml])."""
    try:
        return importlib.import_module("tomllib")
    except ModuleNotFoundError:
        return import_optional("tomli", extra="toml")
