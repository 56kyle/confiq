"""Integration tests pinning env, dotenv, secret-dir aliases, and SyncCapableSource wiring (ADR 0048, 0049, 0065).

Alias translation is source-side and schema-blind, while alias *targets* are validated resolver-side
against the schema path table in the bind phase. These drive the full pipeline through load(),
explain(), ResolutionSpec, and LazyConfig.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING
from typing import ClassVar

import pytest
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import SecretStr

from confiq import ArgparseSource
from confiq import DotenvSource
from confiq import EnvSource
from confiq import FileSource
from confiq import LazyConfig
from confiq import ResolutionSpec
from confiq import SecretDirSource
from confiq import SyncCapableSource
from confiq import explain
from confiq import load
from confiq._explain import SECRET_MASK
from confiq.exceptions import IntermediateBindTargetError
from confiq.exceptions import SchemaError
from confiq.exceptions import UnknownBindTargetError


if TYPE_CHECKING:
    from pathlib import Path


class Database(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    url: str
    password: SecretStr = SecretStr("default-pw")


class AliasSchema(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    database: Database
    port: int


def test_load_with_env_alias_populates_field_from_named_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")
    monkeypatch.setenv("APP__PORT", "5432")

    result = load(AliasSchema, [EnvSource("APP", aliases={"database.url": "DATABASE_URL"})])

    assert isinstance(result, AliasSchema)
    assert result.database.url == "postgres://x"
    assert result.port == 5432


def test_load_with_aliases_only_env_source_works_under_extra_forbid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://12factor")
    monkeypatch.setenv("PORT", "8080")
    monkeypatch.setenv("UNRELATED_HOST_VAR", "must-not-trigger-extra-forbid")

    report = explain(
        AliasSchema,
        [EnvSource(aliases={"database.url": "DATABASE_URL", "port": "PORT"})],
    )

    assert report.value.database.url == "postgres://12factor"
    assert report.value.port == 8080
    assert report["database.url"].source == "env:aliases"
    assert report["port"].source == "env:aliases"


def test_load_with_env_source_from_vars_and_dotenv_prefix_none_works_under_extra_forbid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("dotenv")
    dotenv_path = tmp_path / ".env"
    _ = dotenv_path.write_text("DATABASE_URL=postgres://dotenv\nCOMPOSE_PROJECT_NAME=ignored\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE__URL", "postgres://env-from-vars")
    monkeypatch.setenv("PORT", "9090")
    monkeypatch.setenv("UNRELATED_HOST_VAR", "must-not-trigger-extra-forbid")

    report = explain(
        AliasSchema,
        [
            DotenvSource(dotenv_path, prefix=None, aliases={"database.url": "DATABASE_URL"}),
            EnvSource.from_vars("DATABASE__URL", "PORT"),
        ],
    )

    assert report.value.database.url == "postgres://env-from-vars"
    assert report.value.port == 9090
    assert report["database.url"].source == "env:aliases"
    assert report["database.url"].shadowed == (f"dotenv:{dotenv_path}",)


def test_load_with_env_source_from_vars_rejects_unknown_schema_target() -> None:
    with pytest.raises(UnknownBindTargetError) as exc_info:
        _ = load(AliasSchema, [EnvSource.from_vars("DATABASE__URL", "PORTT")])

    assert exc_info.value.target == "portt"


def test_load_with_dotenv_source_from_vars_works_under_extra_forbid(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    dotenv_path = tmp_path / ".env"
    _ = dotenv_path.write_text(
        "DATABASE__URL=postgres://dotenv-from-vars\nPORT=5432\nCOMPOSE_PROJECT_NAME=ignored\n",
        encoding="utf-8",
    )

    report = explain(
        AliasSchema,
        [DotenvSource.from_vars("DATABASE__URL", "PORT", path=dotenv_path)],
    )

    assert report.value.database.url == "postgres://dotenv-from-vars"
    assert report.value.port == 5432
    assert report["database.url"].source == f"dotenv:{dotenv_path}"


def test_load_with_dotenv_source_from_vars_rejects_unknown_schema_target(tmp_path: Path) -> None:
    pytest.importorskip("dotenv")
    dotenv_path = tmp_path / ".env"
    _ = dotenv_path.write_text("DATABASE__URL=postgres://dotenv-from-vars\nPORTT=5432\n", encoding="utf-8")

    with pytest.raises(UnknownBindTargetError) as exc_info:
        _ = load(AliasSchema, [DotenvSource.from_vars("DATABASE__URL", "PORTT", path=dotenv_path)])

    assert exc_info.value.target == "portt"


def test_load_with_unknown_alias_target_raises_unknown_bind_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")

    with pytest.raises(UnknownBindTargetError) as exc_info:
        load(AliasSchema, [EnvSource("APP", aliases={"databse.url": "DATABASE_URL"})])

    assert exc_info.value.target == "databse.url"
    assert isinstance(exc_info.value, SchemaError)


def test_load_with_intermediate_alias_target_raises_intermediate_bind_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")

    with pytest.raises(IntermediateBindTargetError) as exc_info:
        load(AliasSchema, [EnvSource("APP", aliases={"database": "DATABASE_URL"})])

    assert exc_info.value.target == "database"


def test_secret_dir_source_integrates_with_extra_forbid_and_explain_masking(
    tmp_path: Path,
) -> None:
    config_file = tmp_path / "base.json"
    _ = config_file.write_text('{"database": {"url": "postgres://base"}, "port": 5432}', encoding="utf-8")
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    _ = (secrets_dir / "db-password").write_text("top-secret-db-pw\n", encoding="utf-8")
    _ = (secrets_dir / ".DS_Store").write_text("ignored", encoding="utf-8")

    secret_source = SecretDirSource(secrets_dir, aliases={"database.password": "db-password"})
    report = explain(AliasSchema, [FileSource(config_file), secret_source])

    assert report.value.database.password.get_secret_value() == "top-secret-db-pw"
    assert report["database.password"].source == f"secret-dir:{secrets_dir}"
    assert report["database.password"].is_secret is True
    assert report["database.password"].value == SECRET_MASK
    assert "top-secret-db-pw" not in str(report)


def test_secret_dir_source_validates_alias_targets_against_schema(tmp_path: Path) -> None:
    config_file = tmp_path / "base.json"
    _ = config_file.write_text('{"database": {"url": "postgres://base"}, "port": 5432}', encoding="utf-8")
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()

    bad_secret_source = SecretDirSource(secrets_dir, aliases={"database.passwrd": "db-password"})
    with pytest.raises(UnknownBindTargetError) as exc_info:
        _ = load(AliasSchema, [FileSource(config_file), bad_secret_source])

    assert exc_info.value.target == "database.passwrd"


def test_sync_capable_source_types_mixed_file_env_secret_dir_and_cli_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "base.json"
    _ = config_file.write_text('{"database": {"url": "postgres://base"}, "port": 5432}', encoding="utf-8")
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    _ = (secrets_dir / "DATABASE__PASSWORD").write_text("dir-secret\n", encoding="utf-8")
    monkeypatch.setenv("APP__PORT", "6432")
    cli_source = ArgparseSource(argparse.Namespace(port=7432))

    sources: list[SyncCapableSource] = [
        FileSource(config_file),
        SecretDirSource(secrets_dir),
        EnvSource("APP"),
        cli_source,
    ]
    loaded = load(AliasSchema, sources)
    report = explain(AliasSchema, sources)
    spec = ResolutionSpec(AliasSchema, sources)
    lazy = LazyConfig(AliasSchema, sources)
    lazy.bind()

    assert loaded.port == 7432
    assert loaded.database.password.get_secret_value() == "dir-secret"
    assert report["port"].source == "cli:argparse"
    assert report["port"].shadowed == (f"file:{config_file}", "env:APP")
    assert spec.load() == loaded
    assert lazy.value.port == 7432
