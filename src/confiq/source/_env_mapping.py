"""Shared flat-to-nested translation for environment-shaped sources (ADR 0048, 0065)."""

from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING
from typing import Any

from confiq._paths import insert_mapping_path
from confiq._paths import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping


_LOGGER: logging.Logger = logging.getLogger(__name__)
EMPTY_DELIMITER_MESSAGE: str = "delimiter must be a non-empty string"


def validate_delimiter(delimiter: object) -> None:
    """Refuse a non-str or empty *delimiter* at source construction."""
    if not isinstance(delimiter, str):
        raise TypeError(f"delimiter must be str, got {type(delimiter).__name__}")
    if not delimiter:
        raise ValueError(EMPTY_DELIMITER_MESSAGE)


def validate_str_prefix(prefix: object) -> None:
    """Refuse a non-str *prefix* for sources requiring a string prefix."""
    if not isinstance(prefix, str):
        raise TypeError(f"prefix must be str, got {type(prefix).__name__}")


def validate_optional_prefix(prefix: object) -> None:
    """Refuse a *prefix* that is neither str nor None."""
    if prefix is not None and not isinstance(prefix, str):
        raise TypeError(f"prefix must be str or None, got {type(prefix).__name__}")


def parse_aliases(aliases: object) -> dict[str, str]:
    """Validate *aliases* as a mapping of non-empty dotted paths to non-empty names and return a copy."""
    if aliases is None:
        return {}
    if not is_object_mapping(aliases):
        raise TypeError(f"aliases must be a mapping or None, got {type(aliases).__name__}")
    validated: dict[str, str] = {}
    for target_path, external_name in aliases.items():
        if not isinstance(target_path, str) or not target_path or "" in target_path.split("."):
            raise ValueError(f"alias target path must be a non-empty dotted path, got {target_path!r}")
        if not isinstance(external_name, str) or not external_name:
            raise ValueError(
                f"alias source name for {target_path!r} must be a non-empty string, got {external_name!r}",
            )
        validated[target_path] = external_name
    return validated


def warn_trailing_prefix_delimiter(prefix: str | None, delimiter: str, *, stacklevel: int = 3) -> None:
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
    prefix: str | None,
    delimiter: str,
    aliases: Mapping[str, str],
) -> dict[str, Any]:
    """Translate a flat KEY=VALUE mapping into a nested config-path dictionary (ADR 0048, 0065).

    When *prefix* is a non-empty string, keys matching ``<prefix><delimiter>`` split on
    *delimiter* into lowercase segments. When *prefix* is ``""``, all non-aliased keys split
    on *delimiter*. When *prefix* is None, the convention scan is skipped and only *aliases*
    are extracted. Keys claimed by *aliases* are excluded from the convention scan so they
    rebind cleanly without emitting duplicate keys, and aliases apply last so an explicit
    alias wins over a prefix-matched key targeting the same path. Keys containing empty
    segments are skipped with a warning naming only the key.
    """
    validate_optional_prefix(prefix)
    validate_delimiter(delimiter)
    validated_aliases: dict[str, str] = parse_aliases(aliases)
    result: dict[str, Any] = {}
    if prefix is not None:
        _apply_prefixed_keys(
            result,
            flat,
            prefix=prefix,
            delimiter=delimiter,
            aliased_names=frozenset(validated_aliases.values()),
        )
    _apply_aliases(result, flat, validated_aliases)
    return result


def _apply_prefixed_keys(
    result: dict[str, Any],
    flat: Mapping[str, str | None],
    *,
    prefix: str,
    delimiter: str,
    aliased_names: frozenset[str],
) -> None:
    """Insert non-aliased *flat* keys matching *prefix* into *result* as lowercase nested paths."""
    boundary: str = f"{prefix}{delimiter}" if prefix else ""
    for key, value in flat.items():
        if key in aliased_names:
            continue
        if prefix and not key.startswith(boundary):
            continue
        remainder: str = key[len(boundary) :]
        if not remainder:
            continue
        segments: list[str] = [segment.lower() for segment in remainder.split(delimiter)]
        if "" in segments:
            _LOGGER.warning("Skipping flat config key %r with empty path segment.", key)
            continue
        insert_mapping_path(result, segments, value)


def _apply_aliases(
    result: dict[str, Any],
    flat: Mapping[str, str | None],
    aliases: Mapping[str, str],
) -> None:
    """Insert each present aliased key from *flat* at its declared dotted config path."""
    for target_path, flat_name in aliases.items():
        if flat_name in flat:
            alias_segments: list[str] = target_path.split(".")
            insert_mapping_path(result, alias_segments, flat[flat_name])
