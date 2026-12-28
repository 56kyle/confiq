"""Unit tests pinning the shared flat→nested env translation (`confiq.source._env_mapping`, ADR 0048)."""

from __future__ import annotations

import logging

import pytest

from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


def test_flat_to_nested_splits_prefixed_key_and_lowercases_segments() -> None:
    result = flat_to_nested({"APP__DB__HOST": "h"}, prefix="APP", delimiter="__", aliases={})

    assert result == {"db": {"host": "h"}}


def test_flat_to_nested_ignores_keys_outside_the_prefix_boundary() -> None:
    result = flat_to_nested({"OTHER__PORT": "9999"}, prefix="APP", delimiter="__", aliases={})

    assert result == {}


def test_flat_to_nested_with_empty_prefix_nests_every_key() -> None:
    result = flat_to_nested({"DB__HOST": "h"}, prefix="", delimiter="__", aliases={})

    assert result == {"db": {"host": "h"}}


def test_flat_to_nested_alias_overrides_prefix_convention_at_same_path() -> None:
    result = flat_to_nested(
        {"APP__DATABASE__URL": "from-prefix", "RAW": "from-alias"},
        prefix="APP",
        delimiter="__",
        aliases={"database.url": "RAW"},
    )

    assert result == {"database": {"url": "from-alias"}}


def test_flat_to_nested_alias_with_absent_named_var_contributes_nothing() -> None:
    result = flat_to_nested({}, prefix="APP", delimiter="__", aliases={"database.url": "MISSING"})

    assert result == {}


def test_flat_to_nested_with_empty_delimiter_raises_value_error() -> None:
    with pytest.raises(ValueError, match=EMPTY_DELIMITER_MESSAGE):
        _ = flat_to_nested({"APP": "1"}, prefix="APP", delimiter="", aliases={})


@pytest.mark.parametrize(
    "bad_key",
    [
        pytest.param("APP__DB____HOST", id="consecutive-delimiters"),
        pytest.param("APP__DB__", id="trailing-delimiter"),
        pytest.param("APP____HOST", id="leading-delimiter-after-prefix"),
    ],
)
def test_flat_to_nested_skips_empty_segment_keys_and_warns_without_logging_value(
    bad_key: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    redacted_payload = "do-not-emit-this-value"
    with caplog.at_level(logging.WARNING, logger="confiq.source._env_mapping"):
        result = flat_to_nested(
            {bad_key: redacted_payload, "APP__OK": "yes"},
            prefix="APP",
            delimiter="__",
            aliases={},
        )

    assert result == {"ok": "yes"}
    assert bad_key in caplog.text
    assert redacted_payload not in caplog.text


@pytest.mark.parametrize(
    "bad_target",
    [
        pytest.param("", id="empty-target"),
        pytest.param("db..host", id="consecutive-dots"),
        pytest.param(".host", id="leading-dot"),
        pytest.param("host.", id="trailing-dot"),
    ],
)
def test_flat_to_nested_rejects_malformed_alias_target_paths(bad_target: str) -> None:
    with pytest.raises(ValueError, match="alias target path"):
        _ = flat_to_nested({}, prefix="APP", delimiter="__", aliases={bad_target: "RAW"})


@pytest.mark.parametrize(
    ("prefix", "delimiter", "expected_fragment"),
    [
        pytest.param("APP_", "__", "prefix='APP'", id="single-underscore"),
        pytest.param("APP__", "__", "prefix='APP'", id="double-underscore"),
        pytest.param("APP_-_-", "_-", "prefix='APP'", id="repeated-heterogeneous-delimiter"),
        pytest.param("APP._.", "._", "prefix='APP'", id="mixed-leading-and-full-delimiter"),
        pytest.param("_", "__", "ends with delimiter characters", id="delimiter-only"),
    ],
)
def test_warn_trailing_prefix_delimiter_warns_with_fully_stripped_suggestion(
    prefix: str,
    delimiter: str,
    expected_fragment: str,
) -> None:
    with pytest.warns(UserWarning, match=expected_fragment):
        warn_trailing_prefix_delimiter(prefix, delimiter, stacklevel=2)


@pytest.mark.parametrize(
    ("prefix", "delimiter"),
    [
        pytest.param("", "__", id="empty-prefix"),
        pytest.param("APP", "", id="empty-delimiter"),
        pytest.param("APP", "__", id="clean-prefix"),
    ],
)
def test_warn_trailing_prefix_delimiter_stays_silent_for_clean_inputs(
    prefix: str,
    delimiter: str,
    recwarn: pytest.WarningsRecorder,
) -> None:
    warn_trailing_prefix_delimiter(prefix, delimiter, stacklevel=2)

    assert list(recwarn) == []
