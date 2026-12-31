"""Unit tests pinning the shared flat->nested translation (`confiq.source._env_mapping`, ADR 0048, 0065)."""

from __future__ import annotations

import logging

import pytest

from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE
from confiq.source._env_mapping import derive_var_aliases
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import validate_and_copy_aliases
from confiq.source._env_mapping import validate_delimiter
from confiq.source._env_mapping import validate_optional_prefix
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


def test_flat_to_nested_splits_prefixed_key_and_lowercases_segments() -> None:
    result = flat_to_nested({"APP__DB__HOST": "h"}, prefix="APP", delimiter="__", aliases={})

    assert result == {"db": {"host": "h"}}


def test_flat_to_nested_ignores_keys_outside_the_prefix_boundary() -> None:
    result = flat_to_nested(
        {"APP__PORT": "5432", "APPLE__PORT": "9999", "OTHER__PORT": "8000"}, prefix="APP", delimiter="__", aliases={}
    )

    assert result == {"port": "5432"}


def test_flat_to_nested_replaces_scalar_intermediate_with_deeper_key() -> None:
    result = flat_to_nested(
        {"APP__DB": "connstr", "APP__DB__HOST": "localhost"}, prefix="APP", delimiter="__", aliases={}
    )

    assert result == {"db": {"host": "localhost"}}


def test_flat_to_nested_with_custom_delimiter() -> None:
    result = flat_to_nested({"APP_DB_HOST": "localhost"}, prefix="APP", delimiter="_", aliases={})

    assert result == {"db": {"host": "localhost"}}


def test_flat_to_nested_with_empty_prefix_nests_every_non_aliased_key() -> None:
    result = flat_to_nested({"DB__HOST": "h", "PORT": "5432"}, prefix="", delimiter="__", aliases={})

    assert result == {"db": {"host": "h"}, "port": "5432"}


def test_flat_to_nested_with_none_prefix_extracts_only_declared_aliases() -> None:
    result = flat_to_nested(
        {"PATH": "/usr/bin", "HOME": "/home/user", "DATABASE_URL": "pg://x", "PORT": "8080"},
        prefix=None,
        delimiter="__",
        aliases={"database.url": "DATABASE_URL", "port": "PORT"},
    )

    assert result == {"database": {"url": "pg://x"}, "port": "8080"}


def test_flat_to_nested_excludes_aliased_keys_from_convention_scan() -> None:
    result = flat_to_nested(
        {"SERVER__HOST": "localhost", "DATABASE_URL": "pg://x", "APP__LEGACY": "v"},
        prefix="",
        delimiter="__",
        aliases={"database.url": "DATABASE_URL", "service.legacy": "APP__LEGACY"},
    )

    assert result == {
        "server": {"host": "localhost"},
        "database": {"url": "pg://x"},
        "service": {"legacy": "v"},
    }


def test_flat_to_nested_excludes_aliased_keys_from_convention_scan_when_prefixed() -> None:
    result = flat_to_nested(
        {"APP__SERVER__HOST": "localhost", "APP__LEGACY": "v"},
        prefix="APP",
        delimiter="__",
        aliases={"service.legacy": "APP__LEGACY"},
    )

    assert result == {
        "server": {"host": "localhost"},
        "service": {"legacy": "v"},
    }


def test_flat_to_nested_allows_single_external_key_aliased_to_multiple_targets() -> None:
    result = flat_to_nested(
        {"SHARED_TOKEN": "tok"},
        prefix="",
        delimiter="__",
        aliases={"primary.token": "SHARED_TOKEN", "secondary.token": "SHARED_TOKEN"},
    )

    assert result == {"primary": {"token": "tok"}, "secondary": {"token": "tok"}}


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


def test_flat_to_nested_rejects_empty_alias_source_name() -> None:
    with pytest.raises(ValueError, match="alias source name"):
        _ = flat_to_nested({}, prefix="APP", delimiter="__", aliases={"db.host": ""})


def test_validate_and_copy_aliases_rejects_non_mapping_and_non_string_entries() -> None:
    with pytest.raises(TypeError, match="aliases must be a mapping or None"):
        _ = validate_and_copy_aliases(["AB"])
    with pytest.raises(ValueError, match="alias target path"):
        _ = validate_and_copy_aliases({123: "PORT"})
    with pytest.raises(ValueError, match="alias source name"):
        _ = validate_and_copy_aliases({"port": 123})


def test_prefix_and_delimiter_validators_reject_invalid_types() -> None:
    with pytest.raises(TypeError, match="delimiter must be str"):
        validate_delimiter(None)
    with pytest.raises(TypeError, match="prefix must be str or None"):
        validate_optional_prefix(123)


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
        pytest.param(None, "__", id="none-prefix"),
        pytest.param("", "__", id="empty-prefix"),
        pytest.param("APP", "", id="empty-delimiter"),
        pytest.param("APP", "__", id="clean-prefix"),
    ],
)
def test_warn_trailing_prefix_delimiter_stays_silent_for_clean_inputs(
    prefix: str | None,
    delimiter: str,
    recwarn: pytest.WarningsRecorder,
) -> None:
    warn_trailing_prefix_delimiter(prefix, delimiter, stacklevel=2)

    assert list(recwarn) == []


def test_derive_var_aliases_splits_delimiter_and_lowercases_names() -> None:
    assert derive_var_aliases(["DATABASE_URL", "DATABASE__HOST"], delimiter="__") == {
        "database_url": "DATABASE_URL",
        "database.host": "DATABASE__HOST",
    }
    assert derive_var_aliases(["DB.PORT"], delimiter=".") == {"db.port": "DB.PORT"}


@pytest.mark.parametrize(
    ("names", "delimiter", "exc_type", "pattern"),
    [
        pytest.param([], "", ValueError, EMPTY_DELIMITER_MESSAGE, id="empty-delimiter"),
        pytest.param([], None, TypeError, "delimiter must be str", id="none-delimiter"),
        pytest.param([123], "__", TypeError, "variable name must be str", id="non-str"),
        pytest.param([""], "__", ValueError, "empty segments", id="empty"),
        pytest.param(["DB____HOST"], "__", ValueError, "empty segments", id="empty-segment"),
        pytest.param(["APP.PORT"], "__", ValueError, r"contains '\.' outside delimiter", id="literal-dot"),
        pytest.param(["PORT", "port"], "__", ValueError, "duplicate config path 'port'", id="duplicate-path"),
    ],
)
def test_derive_var_aliases_rejects_invalid_names(
    names: list[object],
    delimiter: object,
    exc_type: type[Exception],
    pattern: str,
) -> None:
    with pytest.raises(exc_type, match=pattern):
        _ = derive_var_aliases(names, delimiter=delimiter)  # pyright: ignore[reportArgumentType]  # exercising runtime guards
