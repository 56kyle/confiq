"""Shared flat-to-nested translation for environment-shaped sources (ADR 0048)."""

from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING
from typing import Any

from confiq._paths import insert_mapping_path


if TYPE_CHECKING:
    from collections.abc import Mapping


_LOGGER: logging.Logger = logging.getLogger(__name__)
EMPTY_DELIMITER_MESSAGE: str = "delimiter must be a non-empty string"


def validate_prefix_and_delimiter(prefix: object, delimiter: object) -> None:
    """Refuse non-str *prefix* or non-str/empty *delimiter* at source construction."""
    if not isinstance(prefix, str):
        raise TypeError(f"prefix must be str, got {type(prefix).__name__}")
    if not isinstance(delimiter, str):
        raise TypeError(f"delimiter must be str, got {type(delimiter).__name__}")
    if not delimiter:
        raise ValueError(EMPTY_DELIMITER_MESSAGE)


def validate_aliases(aliases: Mapping[str, str]) -> None:
    """Refuse any alias target path that is empty or contains empty dotted segments."""
    for target_path in aliases:
        if not target_path or "" in target_path.split("."):
            raise ValueError(f"alias target path must be a non-empty dotted path, got {target_path!r}")


def warn_trailing_prefix_delimiter(prefix: str, delimiter: str, *, stacklevel: int = 3) -> None:
    """Emit UserWarning when a non-empty *prefix* ends with *delimiter* or its leading character (ADR 0064)."""
    if not prefix or not delimiter:
        return
    stripped: str = _strip_trailing_delimiter(prefix, delimiter)
    if stripped == prefix:
        return
    expected_example: str = f"{prefix}{delimiter}FIELD"
    intended_hint: str = f"; pass prefix={stripped!r} if you meant '{stripped}{delimiter}FIELD'" if stripped else ""
    warnings.warn(
        f"prefix {prefix!r} ends with delimiter characters; confiq appends delimiter {delimiter!r} "
        + f"automatically (matching '{expected_example}'{intended_hint}).",
        UserWarning,
        stacklevel=stacklevel,
    )


def _strip_trailing_delimiter(prefix: str, delimiter: str) -> str:
    """Strip repeated trailing copies of *delimiter* or its leading character from *prefix*."""
    stripped: str = prefix
    leading_char: str = delimiter[0]
    while stripped.endswith(delimiter) or stripped.endswith(leading_char):
        stripped = stripped[: -len(delimiter)] if stripped.endswith(delimiter) else stripped.rstrip(leading_char)
    return stripped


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
    validate_prefix_and_delimiter(prefix, delimiter)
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
