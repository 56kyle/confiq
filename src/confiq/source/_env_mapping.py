"""Shared flat-to-nested translation for environment-shaped sources (ADR 0048)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from typing import Any

from confiq._paths import insert_mapping_path


if TYPE_CHECKING:
    from collections.abc import Mapping


_LOGGER: logging.Logger = logging.getLogger(__name__)
EMPTY_DELIMITER_MESSAGE: str = "delimiter must be a non-empty string"


def validate_aliases(aliases: Mapping[str, str]) -> None:
    """Refuse any alias target path that is empty or contains empty dotted segments."""
    for target_path in aliases:
        if not target_path or "" in target_path.split("."):
            raise ValueError(f"alias target path must be a non-empty dotted path, got {target_path!r}")


def flat_to_nested(
    flat: Mapping[str, str | None],
    *,
    prefix: str,
    delimiter: str,
    aliases: Mapping[str, str],
) -> dict[str, Any]:
    """Translate a flat KEY=VALUE mapping into a nested config-path dictionary (ADR 0048).

    Keys matching *prefix* + *delimiter* (or all keys when *prefix* is empty) split on
    *delimiter* into lowercase segments; keys containing empty segments are skipped with a
    warning naming only the key. Aliases apply afterward so an explicit alias wins over the
    prefix convention at the same dotted path. Raises ValueError on empty *delimiter* or
    malformed alias target paths.
    """
    if not delimiter:
        raise ValueError(EMPTY_DELIMITER_MESSAGE)
    validate_aliases(aliases)
    result: dict[str, Any] = {}
    boundary: str = f"{prefix}{delimiter}" if prefix else ""
    for key, value in flat.items():
        if prefix and not key.startswith(boundary):
            continue
        remainder: str = key[len(boundary) :]
        if not remainder:
            continue
        segments: list[str] = [segment.lower() for segment in remainder.split(delimiter)]
        if "" in segments:
            _LOGGER.warning("Skipping environment variable %r with empty path segment.", key)
            continue
        insert_mapping_path(result, segments, value)
    for target_path, flat_name in aliases.items():
        if flat_name in flat:
            alias_segments: list[str] = target_path.split(".")
            insert_mapping_path(result, alias_segments, flat[flat_name])
    return result
