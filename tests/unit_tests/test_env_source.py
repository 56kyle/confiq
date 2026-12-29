"""Unit tests pinning the Stage 3 environment source (`confiq.source._env`)."""

from __future__ import annotations

import pytest

from confiq.source._env import EnvSource
from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE


def test_env_source_fetch_nests_prefixed_vars_and_lowercases_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP__DATABASE__HOST", "localhost")

    assert EnvSource("APP").fetch() == {"database": {"host": "localhost"}}


def test_env_source_fetch_ignores_vars_outside_the_prefix_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP__PORT", "5432")
    monkeypatch.setenv("APPLE__PORT", "9999")

    assert EnvSource("APP").fetch() == {"port": "5432"}


def test_env_source_fetch_with_no_matching_vars_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTHER__PORT", "5432")

    assert EnvSource("CONFIQ_NOPE").fetch() == {}


def test_env_source_fetch_with_scalar_intermediate_replaced_by_deeper_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP__DB", "connstr")
    monkeypatch.setenv("APP__DB__HOST", "localhost")

    assert EnvSource("APP").fetch() == {"db": {"host": "localhost"}}


def test_env_source_fetch_with_custom_delimiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_DB_HOST", "localhost")

    assert EnvSource("APP", delimiter="_").fetch() == {"db": {"host": "localhost"}}


def test_env_source_fetch_with_alias_reads_named_var_into_declared_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")
    monkeypatch.setenv("APP__PORT", "5432")

    fetched = EnvSource("APP", aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {"port": "5432", "database": {"url": "postgres://x"}}


def test_env_source_fetch_with_alias_beats_prefix_convention_at_same_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP__DATABASE__URL", "from-prefix")
    monkeypatch.setenv("DATABASE_URL", "from-alias")

    fetched = EnvSource("APP", aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {"database": {"url": "from-alias"}}


def test_env_source_alias_targets_exposes_declared_config_paths() -> None:
    source = EnvSource("APP", aliases={"database.url": "DATABASE_URL", "port": "PORT"})

    assert set(source.alias_targets) == {"database.url", "port"}


def test_env_source_name_includes_prefix() -> None:
    assert EnvSource("APP").name == "env:APP"


def test_env_source_exposes_profile() -> None:
    assert EnvSource("APP", profile="test").profile == "test"


def test_env_source_init_with_empty_delimiter_raises_value_error() -> None:
    with pytest.raises(ValueError, match=EMPTY_DELIMITER_MESSAGE):
        _ = EnvSource("APP", delimiter="")


def test_env_source_init_rejects_non_str_prefix_and_delimiter() -> None:
    with pytest.raises(TypeError, match="prefix must be str"):
        _ = EnvSource(None)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard
    with pytest.raises(TypeError, match="delimiter must be str"):
        _ = EnvSource("APP", delimiter=None)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_env_source_init_with_malformed_alias_target_raises_value_error() -> None:
    with pytest.raises(ValueError, match="alias target path"):
        _ = EnvSource("APP", aliases={"db..host": "DB_HOST"})


def test_env_source_exposes_aliases_mapping() -> None:
    source = EnvSource("APP", aliases={"database.url": "DATABASE_URL"})

    assert dict(source.aliases) == {"database.url": "DATABASE_URL"}


@pytest.mark.parametrize(
    ("prefix", "delimiter", "expected_hint"),
    [
        pytest.param("APP_", "__", "prefix='APP'", id="single-trailing-underscore"),
        pytest.param("APP__", "__", "prefix='APP'", id="double-trailing-underscore"),
        pytest.param("APP:", ":", "prefix='APP'", id="custom-delimiter-suffix"),
        pytest.param("_", "__", "ends with delimiter characters", id="delimiter-only-prefix"),
    ],
)
def test_env_source_warns_when_prefix_ends_with_delimiter(
    prefix: str,
    delimiter: str,
    expected_hint: str,
) -> None:
    with pytest.warns(UserWarning, match=expected_hint) as recorded:
        _ = EnvSource(prefix, delimiter=delimiter)

    assert recorded[0].filename == __file__


def test_env_source_does_not_warn_before_rejecting_malformed_aliases(recwarn: pytest.WarningsRecorder) -> None:
    with pytest.raises(ValueError, match="alias target path"):
        _ = EnvSource("APP_", aliases={"db..host": "DB_HOST"})

    assert list(recwarn) == []


@pytest.mark.parametrize("prefix", [pytest.param("APP", id="clean"), pytest.param("", id="empty")])
def test_env_source_does_not_warn_for_clean_prefix(prefix: str, recwarn: pytest.WarningsRecorder) -> None:
    _ = EnvSource(prefix)

    assert list(recwarn) == []
