"""Unit tests pinning the Stage 3 dotenv source (`confiq.source._dotenv`)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.source._dotenv import _NO_SELECTOR_MESSAGE
from confiq.source._dotenv import DotenvSource
from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE


if TYPE_CHECKING:
    from pathlib import Path


def test_dotenv_source_with_missing_optional_file_returns_empty(tmp_path: Path) -> None:
    assert DotenvSource(tmp_path / ".env").fetch() == {}


def test_dotenv_source_with_missing_required_file_raises_source_not_found(tmp_path: Path) -> None:
    with pytest.raises(SourceNotFoundError):
        DotenvSource(tmp_path / ".env", required=True).fetch()


def test_dotenv_source_fetch_with_env_file_nests_and_lowercases(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_text("HOST=localhost\nPORT=5432\n")

    assert DotenvSource(path).fetch() == {"host": "localhost", "port": "5432"}


def test_dotenv_source_fetch_with_alias_reads_named_var_into_declared_path(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_text("SERVER__HOST=localhost\nDATABASE_URL=pg://x\n")

    fetched = DotenvSource(path, aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {
        "server": {"host": "localhost"},
        "database": {"url": "pg://x"},
    }


def test_dotenv_source_alias_targets_exposes_declared_config_paths(tmp_path: Path) -> None:
    source = DotenvSource(tmp_path / ".env", aliases={"database.url": "DATABASE_URL"})

    assert tuple(source.alias_targets) == ("database.url",)


def test_dotenv_source_name_includes_path(tmp_path: Path) -> None:
    path = tmp_path / ".env"

    assert DotenvSource(path).name == f"dotenv:{path}"


def test_dotenv_source_fetch_with_non_utf8_file_raises_source_error(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_bytes(b"\xff\xfe\x00invalid")

    with pytest.raises(SourceError) as exc_info:
        DotenvSource(path).fetch()

    assert not isinstance(exc_info.value, SourceNotFoundError)
    assert str(path) in str(exc_info.value)


@pytest.mark.parametrize(
    ("kwargs", "exc_type", "pattern"),
    [
        pytest.param({"path": None}, TypeError, "path must be str or Path", id="none-path"),
        pytest.param({"path": 123}, TypeError, "path must be str or Path", id="int-path"),
        pytest.param({"path": ""}, ValueError, "path must not be empty", id="empty-path"),
        pytest.param({"aliases": {"db..host": "DB_HOST"}}, ValueError, "alias target path", id="malformed-alias"),
        pytest.param({"delimiter": ""}, ValueError, EMPTY_DELIMITER_MESSAGE, id="empty-delimiter"),
        pytest.param({"prefix": 123}, TypeError, "prefix must be str or None", id="int-prefix"),
        pytest.param({"prefix": None}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="none-prefix-no-aliases"),
        pytest.param(
            {"prefix": None, "aliases": {}},
            ValueError,
            re.escape(_NO_SELECTOR_MESSAGE),
            id="none-prefix-empty-aliases",
        ),
        pytest.param({"delimiter": None}, TypeError, "delimiter must be str", id="none-delimiter"),
    ],
)
def test_dotenv_source_init_rejects_invalid_arguments(
    kwargs: dict[str, object],
    exc_type: type[Exception],
    pattern: str,
) -> None:
    with pytest.raises(exc_type, match=pattern):
        _ = DotenvSource(**kwargs)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guards


def test_dotenv_source_fetch_with_prefix_filters_and_strips_prefix(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_text("APP__DATABASE__HOST=localhost\nOTHER__DATABASE__HOST=ignored\n")

    assert DotenvSource(path, prefix="APP").fetch() == {"database": {"host": "localhost"}}


def test_dotenv_source_fetch_with_custom_delimiter(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_text("APP_DATABASE_HOST=localhost\n")

    assert DotenvSource(path, prefix="APP", delimiter="_").fetch() == {"database": {"host": "localhost"}}


def test_dotenv_source_warns_when_prefix_ends_with_delimiter(tmp_path: Path) -> None:
    with pytest.warns(UserWarning, match="prefix='APP'") as recorded:
        _ = DotenvSource(tmp_path / ".env", prefix="APP_")

    assert recorded[0].filename == __file__


def test_dotenv_source_does_not_warn_before_rejecting_malformed_aliases(
    tmp_path: Path,
    recwarn: pytest.WarningsRecorder,
) -> None:
    with pytest.raises(ValueError, match="alias target path"):
        _ = DotenvSource(tmp_path / ".env", prefix="APP_", aliases={"db..host": "DB_HOST"})

    assert list(recwarn) == []


@pytest.mark.parametrize("prefix", [pytest.param("", id="default-empty"), pytest.param("APP", id="clean-prefix")])
def test_dotenv_source_does_not_warn_for_clean_prefix(
    tmp_path: Path,
    prefix: str,
    recwarn: pytest.WarningsRecorder,
) -> None:
    _ = DotenvSource(tmp_path / ".env", prefix=prefix)

    assert list(recwarn) == []


def test_dotenv_source_fetch_combines_prefix_and_aliases(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    path.write_text("APP__DATABASE__HOST=localhost\nOTHER__IGNORED=1\nDATABASE_URL=pg://x\n")

    fetched = DotenvSource(path, prefix="APP", aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {"database": {"host": "localhost", "url": "pg://x"}}


def test_dotenv_source_exposes_aliases_mapping(tmp_path: Path) -> None:
    source = DotenvSource(tmp_path / ".env", aliases={"database.url": "DATABASE_URL"})

    assert dict(source.aliases) == {"database.url": "DATABASE_URL"}


def test_dotenv_source_prefix_none_reads_only_explicit_aliases(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    _ = path.write_text("DATABASE_URL=pg://prod\nCOMPOSE_PROJECT_NAME=demo\nNODE_ENV=production\n")

    fetched = DotenvSource(path, prefix=None, aliases={"database.url": "DATABASE_URL"}).fetch()

    assert fetched == {"database": {"url": "pg://prod"}}


def test_dotenv_source_from_vars_derives_aliases_and_reads_only_declared_vars(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    _ = path.write_text(
        "DATABASE_URL=pg://prod\nDATABASE__HOST=db.internal\nLEGACY_KEY=secret-key\nCOMPOSE_PROJECT_NAME=ignored\n",
    )

    source = DotenvSource.from_vars(
        "DATABASE_URL",
        "DATABASE__HOST",
        path=path,
        aliases={"api_key": "LEGACY_KEY"},
        profile="prod",
    )

    assert source.name == f"dotenv:{path}"
    assert source.profile == "prod"
    assert dict(source.aliases) == {
        "database_url": "DATABASE_URL",
        "database.host": "DATABASE__HOST",
        "api_key": "LEGACY_KEY",
    }
    assert source.fetch() == {
        "database_url": "pg://prod",
        "database": {"host": "db.internal"},
        "api_key": "secret-key",
    }


def test_dotenv_source_from_vars_defaults_path_and_honors_required(tmp_path: Path) -> None:
    assert DotenvSource.from_vars("PORT").name == "dotenv:.env"

    missing = tmp_path / "missing.env"
    assert DotenvSource.from_vars("PORT", path=missing).fetch() == {}
    with pytest.raises(SourceNotFoundError):
        _ = DotenvSource.from_vars("PORT", path=missing, required=True).fetch()


def test_dotenv_source_from_vars_allows_explicit_alias_to_override_derived_path(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    _ = path.write_text("PORT=5432\nCUSTOM_PORT=6432\n")

    assert DotenvSource.from_vars("PORT", path=path, aliases={"port": "CUSTOM_PORT"}).fetch() == {"port": "6432"}


def test_dotenv_source_from_vars_supports_custom_delimiter(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    path = tmp_path / ".env"
    _ = path.write_text("DB_HOST=db.internal\nDB.PORT=7432\n")

    assert DotenvSource.from_vars("DB_HOST", path=path, delimiter="_").fetch() == {"db": {"host": "db.internal"}}
    assert DotenvSource.from_vars("DB.PORT", path=path, delimiter=".").fetch() == {"db": {"port": "7432"}}


@pytest.mark.parametrize(
    ("names", "kwargs", "exc_type", "pattern"),
    [
        pytest.param((), {}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="empty-names"),
        pytest.param(("PORT",), {"path": None}, TypeError, "path must be str or Path", id="none-path"),
        pytest.param(("PORT",), {"path": 123}, TypeError, "path must be str or Path", id="int-path"),
        pytest.param(("PORT",), {"path": ""}, ValueError, "path must not be empty", id="empty-path"),
        pytest.param((123,), {}, TypeError, "variable name must be str", id="non-str-name"),
        pytest.param(("DB____HOST",), {}, ValueError, "empty segments", id="empty-segment"),
        pytest.param(("PORT", "port"), {}, ValueError, "duplicate config path 'port'", id="duplicate-path"),
        pytest.param(("PORT",), {"delimiter": ""}, ValueError, EMPTY_DELIMITER_MESSAGE, id="empty-delimiter"),
        pytest.param(("APP.PORT",), {}, ValueError, r"contains '\.' outside delimiter", id="literal-dot"),
    ],
)
def test_dotenv_source_from_vars_rejects_invalid_inputs(
    names: tuple[object, ...],
    kwargs: dict[str, object],
    exc_type: type[Exception],
    pattern: str,
) -> None:
    with pytest.raises(exc_type, match=pattern):
        _ = DotenvSource.from_vars(*names, **kwargs)  # pyright: ignore[reportArgumentType]  # exercising runtime guards
