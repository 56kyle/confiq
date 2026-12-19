"""YAML configuration loader backed by PyYAML (confiq[yaml])."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from confiq._imports import import_optional
from confiq.loader._loader import ensure_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType


class YamlLoader:
    """YAML bytes loader using PyYAML (confiq[yaml])."""

    suffixes: frozenset[str] = frozenset({".yaml", ".yml"})

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse YAML bytes, returning an empty mapping for blank or null documents.

        Raises ImportError when PyYAML is absent, propagates yaml.YAMLError on malformed YAML,
        and raises ValueError for non-mapping top levels.
        """
        yaml_module: ModuleType = import_optional("yaml", extra="yaml")
        parsed: object = yaml_module.safe_load(raw)  # pyright: ignore[reportAny]  # optional-dep module attr is Any
        if parsed is None:
            return {}
        return ensure_mapping(parsed)
