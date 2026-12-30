"""Unit tests pinning SecretDirSource (`confiq.source._secret_dir`, ADR 0065)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.source import AliasedSource
from confiq.source import SyncSource
from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE
from confiq.source._secret_dir import _NO_SELECTOR_MESSAGE
from confiq.source._secret_dir import SecretDirSource


if TYPE_CHECKING:
    from collections.abc import Mapping


def test_secret_dir_source_satisfies_sync_and_aliased_source_protocols(tmp_path: Path) -> None:
    source = SecretDirSource(tmp_path, aliases={"db.password": "db-password"})

    assert isinstance(source, SyncSource)
    assert isinstance(source, AliasedSource)
    assert source.name == f"secret-dir:{tmp_path}"
    assert source.profile is None
    assert dict(source.aliases) == {"db.password": "db-password"}
    assert tuple(source.alias_targets) == ("db.password",)


def test_secret_dir_source_defaults_to_run_secrets_and_optional() -> None:
    source = SecretDirSource()

    assert source.name == f"secret-dir:{Path('/run/secrets')}"
    assert source.profile is None


def test_secret_dir_source_missing_optional_directory_returns_empty(tmp_path: Path) -> None:
    assert SecretDirSource(tmp_path / "missing").fetch() == {}


def test_secret_dir_source_missing_required_directory_raises_source_not_found(tmp_path: Path) -> None:
    missing = tmp_path / "missing"

    with pytest.raises(SourceNotFoundError) as exc_info:
        _ = SecretDirSource(missing, required=True).fetch()

    assert exc_info.value.source_name == f"secret-dir:{missing}"
    assert str(exc_info.value) == f"secret-dir:{missing}: directory not found"


def test_secret_dir_source_non_directory_path_raises_source_error(tmp_path: Path) -> None:
    regular_file = tmp_path / "not_a_dir"
    _ = regular_file.write_text("secret", encoding="utf-8")

    with pytest.raises(SourceError, match="path is not a directory") as exc_info:
        _ = SecretDirSource(regular_file).fetch()

    assert not isinstance(exc_info.value, SourceNotFoundError)


def test_secret_dir_source_nests_filenames_lowercases_and_strips_trailing_newlines(tmp_path: Path) -> None:
    _ = (tmp_path / "DATABASE__PASSWORD").write_bytes(b"  p@ss word  \r\n")
    _ = (tmp_path / "TLS__KEY").write_bytes(b"line1\r\nline2\n\n")
    _ = (tmp_path / "api_key").write_bytes(b"tok-123\n")

    fetched: Mapping[str, object] = SecretDirSource(tmp_path).fetch()

    assert fetched == {
        "database": {"password": "  p@ss word  "},
        "tls": {"key": "line1\r\nline2"},
        "api_key": "tok-123",
    }


def test_secret_dir_source_preserves_trailing_newlines_when_strip_newlines_is_false(tmp_path: Path) -> None:
    _ = (tmp_path / "TOKEN").write_bytes(b"tok\r\n")

    fetched = SecretDirSource(tmp_path, strip_newlines=False).fetch()

    assert fetched == {"token": "tok\r\n"}


def test_secret_dir_source_skips_dotfiles_and_subdirectories_by_default(tmp_path: Path) -> None:
    _ = (tmp_path / ".DS_Store").write_text("junk", encoding="utf-8")
    k8s_data_dir = tmp_path / "..2026_12_29_00_00_00"
    k8s_data_dir.mkdir()
    _ = (k8s_data_dir / "API_KEY").write_text("internal-snapshot", encoding="utf-8")
    (tmp_path / "nested_dir").mkdir()
    _ = (tmp_path / "nested_dir" / "IGNORED").write_text("ignored", encoding="utf-8")
    _ = (tmp_path / "API_KEY").write_text("real-key\n", encoding="utf-8")

    fetched = SecretDirSource(tmp_path).fetch()

    assert fetched == {"api_key": "real-key"}


def test_secret_dir_source_follows_kubernetes_style_file_symlinks_and_skips_dot_symlink(tmp_path: Path) -> None:
    snapshot_dir = tmp_path / "..2026_12_29_12_00_00"
    snapshot_dir.mkdir()
    _ = (snapshot_dir / "DATABASE__PASSWORD").write_text("k8s-secret\n", encoding="utf-8")
    data_link = tmp_path / "..data"
    secret_link = tmp_path / "DATABASE__PASSWORD"
    try:
        data_link.symlink_to(snapshot_dir, target_is_directory=True)
        secret_link.symlink_to(data_link / "DATABASE__PASSWORD")
    except OSError:
        pytest.skip("symlinks require elevated privileges on this platform")

    fetched = SecretDirSource(tmp_path).fetch()

    assert fetched == {"database": {"password": "k8s-secret"}}


def test_secret_dir_source_ignores_unmatched_broken_symlink(tmp_path: Path) -> None:
    unrelated_broken = tmp_path / "OTHER__TOKEN"
    try:
        unrelated_broken.symlink_to(tmp_path / "missing_other")
    except OSError:
        pytest.skip("symlinks require elevated privileges on this platform")

    assert SecretDirSource(tmp_path, prefix="APP").fetch() == {}


def test_secret_dir_source_raises_source_error_on_matching_broken_symlink(tmp_path: Path) -> None:
    broken = tmp_path / "APP__TOKEN"
    try:
        broken.symlink_to(tmp_path / "missing_target")
    except OSError:
        pytest.skip("symlinks require elevated privileges on this platform")

    with pytest.raises(SourceError, match="broken symlink 'APP__TOKEN'"):
        _ = SecretDirSource(tmp_path, prefix="APP").fetch()


def test_secret_dir_source_raises_source_error_on_aliased_broken_symlink(tmp_path: Path) -> None:
    broken = tmp_path / "db-password"
    try:
        broken.symlink_to(tmp_path / "missing_target")
    except OSError:
        pytest.skip("symlinks require elevated privileges on this platform")

    with pytest.raises(SourceError, match="broken symlink 'db-password'"):
        _ = SecretDirSource(tmp_path, prefix=None, aliases={"database.password": "db-password"}).fetch()


def test_secret_dir_source_prefix_filters_before_reading_unrelated_or_boundary_only_files(tmp_path: Path) -> None:
    _ = (tmp_path / "APP__DB__PASSWORD").write_text("db-pass\n", encoding="utf-8")
    _ = (tmp_path / "APP__").write_bytes(b"\xff\xfe\x00binary-boundary-only")
    _ = (tmp_path / "OTHER__CERT.der").write_bytes(b"\xff\xfe\x00\x01binary")

    fetched = SecretDirSource(tmp_path, prefix="APP").fetch()

    assert fetched == {"db": {"password": "db-pass"}}


def test_secret_dir_source_prefix_none_reads_only_explicit_aliases(tmp_path: Path) -> None:
    _ = (tmp_path / "db-password").write_text("secret-pw\n", encoding="utf-8")
    _ = (tmp_path / "tls.der").write_bytes(b"\xff\xfe\x00binary")
    _ = (tmp_path / "OTHER_SECRET").write_text("ignored\n", encoding="utf-8")

    fetched = SecretDirSource(
        tmp_path,
        prefix=None,
        aliases={"database.password": "db-password"},
    ).fetch()

    assert fetched == {"database": {"password": "secret-pw"}}


def test_secret_dir_source_skips_absent_alias_and_aliased_subdirectory(tmp_path: Path) -> None:
    (tmp_path / "subdir_secret").mkdir()

    fetched = SecretDirSource(
        tmp_path,
        prefix=None,
        aliases={"missing": "no-such-file", "dir": "subdir_secret"},
    ).fetch()

    assert fetched == {}


def test_secret_dir_source_alias_rebinds_without_emitting_duplicate_key_and_beats_prefix(tmp_path: Path) -> None:
    _ = (tmp_path / "db-password").write_text("aliased-pw\n", encoding="utf-8")
    _ = (tmp_path / "DATABASE__PASSWORD").write_text("prefixed-pw\n", encoding="utf-8")
    _ = (tmp_path / "API_KEY").write_text("api-tok\n", encoding="utf-8")

    fetched = SecretDirSource(tmp_path, aliases={"database.password": "db-password"}).fetch()

    assert fetched == {
        "database": {"password": "aliased-pw"},
        "api_key": "api-tok",
    }


def test_secret_dir_source_allows_explicitly_aliased_dotfile(tmp_path: Path) -> None:
    _ = (tmp_path / ".token").write_text("hidden-tok\n", encoding="utf-8")

    fetched = SecretDirSource(tmp_path, prefix=None, aliases={"auth.token": ".token"}).fetch()

    assert fetched == {"auth": {"token": "hidden-tok"}}


def test_secret_dir_source_decode_error_raises_source_error_without_leaking_bytes_or_cause(tmp_path: Path) -> None:
    secret_bytes = b"\xff\xfeSECRET_PAYLOAD_SHOULD_NOT_APPEAR"
    _ = (tmp_path / "API_KEY").write_bytes(secret_bytes)

    with pytest.raises(SourceError) as exc_info:
        _ = SecretDirSource(tmp_path).fetch()

    assert not isinstance(exc_info.value, SourceNotFoundError)
    assert "API_KEY" in str(exc_info.value)
    assert "SECRET_PAYLOAD_SHOULD_NOT_APPEAR" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_secret_dir_source_custom_encoding_and_delimiter(tmp_path: Path) -> None:
    _ = (tmp_path / "DB_PASSWORD").write_bytes("café\n".encode("latin-1"))

    fetched = SecretDirSource(tmp_path, delimiter="_", encoding="latin-1").fetch()

    assert fetched == {"db": {"password": "café"}}


@pytest.mark.parametrize(
    ("kwargs", "exc_type", "pattern"),
    [
        pytest.param({"path": None}, TypeError, "path must be str or Path", id="none-path"),
        pytest.param({"path": "   "}, ValueError, "path must not be empty", id="blank-path"),
        pytest.param({"prefix": 123}, TypeError, "prefix must be str or None", id="int-prefix"),
        pytest.param({"prefix": "APP_", "delimiter": ""}, ValueError, EMPTY_DELIMITER_MESSAGE, id="empty-delimiter"),
        pytest.param({"prefix": "APP_", "delimiter": None}, TypeError, "delimiter must be str", id="none-delimiter"),
        pytest.param({"prefix": "APP_", "encoding": None}, TypeError, "encoding must be str", id="none-encoding"),
        pytest.param(
            {"prefix": "APP_", "encoding": " "},
            ValueError,
            "encoding must be a non-empty string",
            id="blank-encoding",
        ),
        pytest.param(
            {"prefix": "APP_", "encoding": "definitely-not-a-codec"},
            LookupError,
            "unknown encoding",
            id="unknown-encoding",
        ),
        pytest.param({"prefix": "APP_", "encoding": "hex"}, LookupError, "text encoding", id="non-text-encoding"),
        pytest.param({"prefix": None}, ValueError, re.escape(_NO_SELECTOR_MESSAGE), id="none-prefix-no-aliases"),
        pytest.param(
            {"prefix": None, "aliases": {}},
            ValueError,
            re.escape(_NO_SELECTOR_MESSAGE),
            id="none-prefix-empty-aliases",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": ["AB"]},
            TypeError,
            "aliases must be a mapping or None",
            id="non-mapping-aliases",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db..pw": "pw"}},
            ValueError,
            "alias target path",
            id="malformed-alias-target",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db.pw": "sub/secret"}},
            ValueError,
            "single filename",
            id="alias-slash",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db.pw": r"sub\secret"}},
            ValueError,
            "single filename",
            id="alias-backslash",
        ),
        pytest.param(
            {"prefix": "APP_", "aliases": {"db.pw": "bad\x00name"}},
            ValueError,
            "single filename",
            id="alias-nul-byte",
        ),
        pytest.param({"prefix": "APP_", "aliases": {"db.pw": "."}}, ValueError, "single filename", id="alias-dot"),
        pytest.param({"prefix": "APP_", "aliases": {"db.pw": ".."}}, ValueError, "single filename", id="alias-dotdot"),
    ],
)
def test_secret_dir_source_init_validates_arguments_before_warning(
    kwargs: dict[str, object],
    exc_type: type[Exception],
    pattern: str,
    recwarn: pytest.WarningsRecorder,
) -> None:
    with pytest.raises(exc_type, match=pattern):
        _ = SecretDirSource(**kwargs)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guards

    assert list(recwarn) == []


def test_secret_dir_source_warns_when_prefix_ends_with_delimiter() -> None:
    with pytest.warns(UserWarning, match="prefix='APP'") as recorded:
        _ = SecretDirSource("/run/secrets", prefix="APP_")

    assert recorded[0].filename == __file__


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"prefix": ""}, id="empty-prefix"),
        pytest.param({"prefix": "APP"}, id="clean-prefix"),
        pytest.param({"prefix": None, "aliases": {"db.pw": "db-pw"}}, id="aliases-only"),
    ],
)
def test_secret_dir_source_stays_silent_for_clean_prefixes(
    kwargs: dict[str, object],
    recwarn: pytest.WarningsRecorder,
) -> None:
    _ = SecretDirSource("/run/secrets", **kwargs)  # pyright: ignore[reportArgumentType]  # parametrized clean kwargs

    assert list(recwarn) == []
