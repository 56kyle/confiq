"""Unit tests pinning the thin os.environ shell (`confiq.source._env`, ADR 0048, 0065).

Pure flat-to-nested translation edge cases live in ``test_env_mapping.py``; this module
pins EnvSource construction contracts, naming, and thin ``os.environ`` boundary wiring.
"""

from __future__ import annotations

import re

import pytest

from confiq.source._env import _EMPTY_PREFIX_MESSAGE
from confiq.source._env import _NO_SELECTOR_MESSAGE
from confiq.source._env import EnvSource
from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE


def test_env_source_fetch_reads_prefixed_and_aliased_vars_from_os_environ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP__DATABASE__HOST", "localhost")
    monkeypatch.setenv("APP__DATABASE__URL", "from-prefix")
    monkeypatch.setenv("DATABASE_URL", "from-alias")
    monkeypatch.setenv("APPLE__PORT", "9999")

    fetched = EnvSource("APP", aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {"database": {"host": "localhost", "url": "from-alias"}}


def test_env_source_accepts_prefix_as_keyword_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP__PORT", "5432")

    assert EnvSource(prefix="APP").fetch() == {"port": "5432"}


def test_env_source_aliases_only_reads_declared_vars_without_scanning_ambient_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://prod")
    monkeypatch.setenv("UNRELATED_HOST_SECRET", "should-never-appear")
    monkeypatch.delenv("MISSING_VAR", raising=False)

    source = EnvSource(aliases={"database.url": "DATABASE_URL", "missing": "MISSING_VAR"})

    assert source.name == "env:aliases"
    assert source.fetch() == {"database": {"url": "postgres://prod"}}


def test_env_source_fetch_with_custom_delimiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_DB_HOST", "localhost")

    assert EnvSource("APP", delimiter="_").fetch() == {"db": {"host": "localhost"}}


def test_env_source_exposes_name_profile_and_aliases() -> None:
    source = EnvSource("APP", aliases={"database.url": "DATABASE_URL", "port": "PORT"}, profile="prod")

    assert source.name == "env:APP"
    assert source.profile == "prod"
    assert dict(source.aliases) == {"database.url": "DATABASE_URL", "port": "PORT"}
    assert set(source.alias_targets) == {"database.url", "port"}


@pytest.mark.parametrize(
    ("kwargs", "exc_type", "pattern"),
    [
        pytest.param({"prefix": ""}, ValueError, re.escape(_EMPTY_PREFIX_MESSAGE), id="empty-prefix"),
        pytest.param(
            {"prefix": "", "aliases": {"port": "PORT"}},
            ValueError,
            re.escape(_EMPTY_PREFIX_MESSAGE),
            id="empty-prefix-with-aliases",
        ),
        pytest.param({}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="no-args"),
        pytest.param({"prefix": None}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="none-prefix"),
        pytest.param({"aliases": {}}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="empty-aliases"),
        pytest.param({"prefix": 123}, TypeError, "prefix must be str or None", id="int-prefix"),
        pytest.param({"prefix": "APP", "delimiter": None}, TypeError, "delimiter must be str", id="none-delimiter"),
        pytest.param({"prefix": "APP", "delimiter": ""}, ValueError, EMPTY_DELIMITER_MESSAGE, id="empty-delimiter"),
        pytest.param(
            {"prefix": "APP_", "aliases": ["AB"]},
            TypeError,
            "aliases must be a mapping or None",
            id="non-mapping-aliases",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db..host": "DB_HOST"}},
            ValueError,
            "alias target path",
            id="malformed-alias-target",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db.host": ""}},
            ValueError,
            "alias source name",
            id="empty-alias-source-name",
        ),
    ],
)
def test_env_source_init_validates_arguments_before_warning(
    kwargs: dict[str, object],
    exc_type: type[Exception],
    pattern: str,
    recwarn: pytest.WarningsRecorder,
) -> None:
    with pytest.raises(exc_type, match=pattern):
        _ = EnvSource(**kwargs)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guards

    assert list(recwarn) == []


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


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"prefix": "APP"}, id="clean-prefix"),
        pytest.param({"aliases": {"port": "PORT"}}, id="aliases-only"),
    ],
)
def test_env_source_does_not_warn_for_clean_prefix_or_aliases_only(
    kwargs: dict[str, object],
    recwarn: pytest.WarningsRecorder,
) -> None:
    _ = EnvSource(**kwargs)  # pyright: ignore[reportArgumentType]  # parametrized clean kwargs

    assert list(recwarn) == []
