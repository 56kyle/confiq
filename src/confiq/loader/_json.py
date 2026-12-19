"""JSON configuration loader backed by the standard library."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import Any

from confiq.loader._loader import ensure_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping


class JsonLoader:
    """JSON bytes loader using stdlib json (no optional extra required)."""

    suffixes: frozenset[str] = frozenset({".json"})

    def parse(self, raw: bytes) -> Mapping[str, Any]:
        """Parse JSON bytes, returning an empty mapping for blank input.

        Propagates json.JSONDecodeError for invalid JSON and ValueError for non-mapping top levels.
        """
        if not raw.strip():
            return {}
        decoded: object = json.loads(raw)  # pyright: ignore[reportAny]  # json.loads returns Any
        return ensure_mapping(decoded)
