"""Integration tests pinning `explain()` and `explain_async()` end to end (ADR 0055, 0056)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
import typing_extensions
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Secret
from pydantic import SecretBytes
from pydantic import SecretStr

from confiq import EnvSource
from confiq import Explanation
from confiq import FieldOrigin
from confiq import MemorySource
from confiq import ResolutionSpec
from confiq import SchemalessConfig
from confiq import explain
from confiq import explain_async
from confiq._explain import SECRET_MASK
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from tests.helpers import AsyncMemorySource


if TYPE_CHECKING:
    from typing import ClassVar


class _Db(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    host: str = "localhost"
    port: int = 5432
    password: SecretStr = SecretStr("")


class _Settings(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    db: _Db = _Db()
    api_key: SecretStr | None = None
    pin: Secret[int] = Secret(0)
    raw: SecretBytes = SecretBytes(b"")


class _ExtraAllowed(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="allow")

    host: str


@dataclass(frozen=True)
class _DcSettings:
    host: str
    password: SecretStr


class _TdSettings(typing_extensions.TypedDict):
    host: str
    password: SecretStr
    optional_note: typing_extensions.NotRequired[str]


def test_explain_records_winner_shadowed_trail_defaults_and_masks_secrets() -> None:
    base = MemorySource({"db": {"host": "base-host", "port": 5432}}, name="file:base.toml")
    local = MemorySource({"db": {"host": "local-host"}}, name="file:local.toml")
    env = MemorySource(
        {"db": {"host": "prod-host", "password": "super-secret-password"}, "pin": 9876, "raw": b"secret-bytes"},
        name="env:APP",
    )

    result = explain(_Settings, [base, local, env])

    assert isinstance(result, Explanation)
    assert isinstance(result.value, _Settings)
    assert result.value.db.host == "prod-host"
    assert result.value.db.password.get_secret_value() == "super-secret-password"

    by_path = {entry.path: entry for entry in result.entries}
    assert by_path["db.host"] == FieldOrigin(
        path="db.host",
        value="prod-host",
        source="env:APP",
        shadowed=("file:base.toml", "file:local.toml"),
        is_secret=False,
    )
    assert by_path["db.port"] == FieldOrigin(
        path="db.port",
        value=5432,
        source="file:base.toml",
        shadowed=(),
        is_secret=False,
    )
    assert by_path["db.password"] == FieldOrigin(
        path="db.password",
        value=SECRET_MASK,
        source="env:APP",
        shadowed=(),
        is_secret=True,
    )
    assert by_path["pin"].value == SECRET_MASK
    assert by_path["pin"].is_secret is True
    assert by_path["raw"].value == SECRET_MASK
    assert by_path["raw"].is_secret is True
    assert by_path["api_key"] == FieldOrigin(
        path="api_key",
        value=None,
        source=None,
        shadowed=(),
        is_secret=True,
    )

    rendered = str(result)
    assert "super-secret-password" not in rendered
    assert "9876" not in rendered
    assert "secret-bytes" not in rendered
    assert "overriding file:base.toml, file:local.toml" in rendered
    assert "<default>" in rendered


def test_resolution_spec_explain_and_explain_async_resolve_spec() -> None:
    spec = ResolutionSpec(_Settings, [MemorySource({"db": {"host": "spec-host"}}, name="mem")])

    sync_result = spec.explain()
    async_result = asyncio.run(spec.explain_async())

    assert sync_result == async_result
    assert sync_result.value.db.host == "spec-host"
    by_path = {entry.path: entry for entry in sync_result.entries}
    assert by_path["db.host"].source == "mem"
    assert by_path["db.port"].source is None


def test_explain_masks_secrets_for_dataclass_schema() -> None:
    dc_result = explain(_DcSettings, [MemorySource({"host": "h", "password": "pw"}, name="mem")])

    assert "pw" not in str(dc_result)
    assert {entry.path for entry in dc_result.entries} == {"host", "password"}


def test_explain_masks_secrets_for_typeddict_and_skips_omitted_not_required() -> None:
    td_result = explain(_TdSettings, [MemorySource({"host": "h", "password": "pw"}, name="mem")])

    assert "pw" not in str(td_result)
    assert {entry.path for entry in td_result.entries} == {"host", "password"}


def test_explain_includes_extra_allowed_fields() -> None:
    allowed = explain(_ExtraAllowed, [MemorySource({"host": "h", "extra_flag": 42}, name="mem")])

    assert {entry.path for entry in allowed.entries} == {"host", "extra_flag"}


def test_explain_ignores_dropped_unknown_keys_including_method_names() -> None:
    ignored = explain(_Db, [MemorySource({"host": "h", "unknown_key": 42, "model_dump": "x"}, name="mem")])

    paths = {entry.path for entry in ignored.entries}
    assert "unknown_key" not in paths
    assert "model_dump" not in paths


class _DictAndOptionalSchema(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    labels: dict[str, str]
    fallback: _Db | None = None
    secret_bag: Secret[dict[str, str]] = Secret({})


def test_explain_suppresses_parent_entry_for_populated_dict_and_optional_model() -> None:
    result = explain(
        _DictAndOptionalSchema,
        [MemorySource({"labels": {"env": "prod"}, "fallback": {"host": "backup"}}, name="mem")],
    )

    by_path = {entry.path: entry for entry in result.entries}
    assert "labels" not in by_path
    assert "fallback" not in by_path
    assert by_path["labels.env"] == FieldOrigin(path="labels.env", value="prod", source="mem")
    assert by_path["fallback.host"] == FieldOrigin(path="fallback.host", value="backup", source="mem")


def test_explain_collapses_secret_mapping_without_leaking_keys() -> None:
    result = explain(
        _DictAndOptionalSchema,
        [MemorySource({"labels": {"env": "prod"}, "secret_bag": {"api": "top-secret-token"}}, name="vault")],
    )

    by_path = {entry.path: entry for entry in result.entries}
    assert "secret_bag.api" not in by_path
    assert by_path["secret_bag"] == FieldOrigin(
        path="secret_bag",
        value=SECRET_MASK,
        source="vault",
        shadowed=(),
        is_secret=True,
    )
    assert "top-secret-token" not in str(result)


def test_explain_collapsed_secret_mapping_reports_highest_precedence_winner_and_shadowed_trail() -> None:
    low = MemorySource(
        {"labels": {"env": "prod"}, "secret_bag": {"user": "admin", "token": "old"}},
        name="file:base.toml",
    )
    mid = MemorySource({"secret_bag": {"extra": "mid-val"}}, name="file:local.toml")
    high = MemorySource({"secret_bag": {"user": "root"}}, name="env:APP")

    result = explain(_DictAndOptionalSchema, [low, mid, high])

    by_path = {entry.path: entry for entry in result.entries}
    assert by_path["secret_bag"] == FieldOrigin(
        path="secret_bag",
        value=SECRET_MASK,
        source="env:APP",
        shadowed=("file:base.toml", "file:local.toml"),
        is_secret=True,
    )
    rendered = str(result)
    assert "admin" not in rendered
    assert "old" not in rendered
    assert "root" not in rendered
    assert "mid-val" not in rendered


def test_explain_schemaless_with_env_aliases_returns_merged_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://prod")
    base = MemorySource({"database": {"url": "postgres://local"}}, name="file:base.toml")
    env = EnvSource("APP", aliases={"database.url": "DATABASE_URL"})

    result = explain(SchemalessConfig, [base, env])

    assert isinstance(result.value, SchemalessConfig)
    assert result.value["database"]["url"] == "postgres://prod"
    assert result.entries == (
        FieldOrigin(
            path="database.url",
            value="postgres://prod",
            source="env:APP",
            shadowed=("file:base.toml",),
            is_secret=False,
        ),
    )


def test_explain_rejects_async_only_source_pointing_to_explain_async() -> None:
    with pytest.raises(AsyncRequiredError) as exc_info:
        explain(_Db, [AsyncMemorySource({"host": "async-host"}, name="vault")])  # pyright: ignore[reportArgumentType]  # exercising sync rejection guard

    message = str(exc_info.value)
    assert "vault" in message
    assert "explain_async()" in message
    assert "spec.explain_async()" not in message


def test_resolution_spec_explain_rejects_async_only_source_pointing_to_spec_explain_async() -> None:
    spec = ResolutionSpec(_Db, [AsyncMemorySource({"host": "async-host"}, name="vault")])

    with pytest.raises(AsyncRequiredError) as exc_info:
        _ = spec.explain()

    message = str(exc_info.value)
    assert "vault" in message
    assert "spec.explain_async()" in message


def test_resolution_spec_explain_async_resolves_mixed_sync_and_async_sources() -> None:
    low = MemorySource({"db": {"host": "sync-host"}}, name="file:base.toml")
    high = AsyncMemorySource({"db": {"host": "async-host", "password": "async-secret"}}, name="vault")
    spec = ResolutionSpec(_Settings, [low, high])

    result = asyncio.run(spec.explain_async())

    assert result.value.db.host == "async-host"
    by_path = {entry.path: entry for entry in result.entries}
    assert by_path["db.host"].source == "vault"
    assert by_path["db.host"].shadowed == ("file:base.toml",)
    assert by_path["db.password"].value == SECRET_MASK
    assert "async-secret" not in str(result)


def test_explain_async_schemaless_resolves_async_sources() -> None:
    low = MemorySource({"database": {"url": "postgres://local"}}, name="file:base.toml")
    high = AsyncMemorySource({"database": {"url": "postgres://prod"}}, name="vault")

    convenience = asyncio.run(explain_async(SchemalessConfig, [low, high]))
    via_spec = asyncio.run(ResolutionSpec.schemaless([low, high]).explain_async())

    assert isinstance(convenience.value, SchemalessConfig)
    assert convenience.value["database"]["url"] == "postgres://prod"
    assert convenience == via_spec


def test_explain_async_resolves_mixed_sync_and_async_sources() -> None:
    low = MemorySource({"db": {"host": "sync-host"}}, name="file:base.toml")
    high = AsyncMemorySource({"db": {"host": "async-host", "password": "async-secret"}}, name="vault")

    result = asyncio.run(explain_async(_Settings, [low, high]))

    assert result.value.db.host == "async-host"
    by_path = {entry.path: entry for entry in result.entries}
    assert by_path["db.host"].source == "vault"
    assert by_path["db.host"].shadowed == ("file:base.toml",)
    assert by_path["db.password"].value == SECRET_MASK
    assert "async-secret" not in str(result)


def test_explain_propagates_validation_error_without_leaking_secret_input() -> None:
    bad_input = "bad-pin-value"

    with pytest.raises(ConfigValidationError) as exc_info:
        explain(_Settings, [MemorySource({"pin": bad_input}, name="env:APP")])

    assert exc_info.value.field_path == "pin"
    assert exc_info.value.original is None
    assert bad_input not in str(exc_info.value)


def test_explain_preserves_dotted_keys_in_typed_mapping() -> None:
    low = MemorySource(
        {"labels": {"app.kubernetes.io/env": "dev", "app.kubernetes.io/part-of": "core"}},
        name="file:base.toml",
    )
    high = MemorySource({"labels": {"app.kubernetes.io/env": "prod"}}, name="file:prod.toml")

    typed = explain(_DictAndOptionalSchema, [low, high])
    typed_by_path = {entry.path: entry for entry in typed.entries}
    assert typed_by_path["labels.app.kubernetes.io/env"] == FieldOrigin(
        path="labels.app.kubernetes.io/env",
        value="prod",
        source="file:prod.toml",
        shadowed=("file:base.toml",),
        is_secret=False,
    )
    assert typed_by_path["labels.app.kubernetes.io/part-of"] == FieldOrigin(
        path="labels.app.kubernetes.io/part-of",
        value="core",
        source="file:base.toml",
        shadowed=(),
        is_secret=False,
    )
    assert "labels.app.kubernetes.io/env = 'prod'" in str(typed)


def test_explain_preserves_dotted_keys_in_schemaless_mapping() -> None:
    low = MemorySource(
        {"labels": {"app.kubernetes.io/env": "dev", "app.kubernetes.io/part-of": "core"}},
        name="file:base.toml",
    )
    high = MemorySource({"labels": {"app.kubernetes.io/env": "prod"}}, name="file:prod.toml")

    schemaless = explain(SchemalessConfig, [low, high])
    assert schemaless["labels.app.kubernetes.io/env"].value == "prod"
    assert schemaless["labels.app.kubernetes.io/part-of"].value == "core"
    assert "labels.app.kubernetes.io/env" in schemaless
    assert schemaless.get("labels.missing") is None


def test_explain_and_spec_explain_skip_profile_excluded_async_source() -> None:
    base = MemorySource({"host": "sync-host"}, name="base")
    dev_async = AsyncMemorySource({"host": "dev-host"}, name="dev-vault", profile="dev")

    assert ResolutionSpec(_Db, [base, dev_async], profile="prod").explain().value.host == "sync-host"
    assert ResolutionSpec(_Db, [base, dev_async]).explain().value.host == "sync-host"
    assert explain(_Db, [base, dev_async], profile="prod").value.host == "sync-host"  # pyright: ignore[reportArgumentType]  # exercising profile-filtered runtime sync guard


def test_explain_and_spec_explain_reject_matching_profile_async_source() -> None:
    base = MemorySource({"host": "sync-host"}, name="base")
    dev_async = AsyncMemorySource({"host": "dev-host"}, name="dev-vault", profile="dev")

    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*spec\.explain_async\(\)"):
        _ = ResolutionSpec(_Db, [base, dev_async], profile="dev").explain()
    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*explain_async\(\)"):
        _ = explain(_Db, [base, dev_async], profile="dev")  # pyright: ignore[reportArgumentType]  # exercising profile-filtered runtime sync guard


def test_explain_rejects_non_str_profile_before_sync_source_check() -> None:
    untagged_async = AsyncMemorySource({"host": "async-host"}, name="vault")

    with pytest.raises(TypeError, match=r"expected profile to be str or None"):
        _ = explain(_Db, [untagged_async], profile=123)  # pyright: ignore[reportArgumentType]  # exercising profile guard before sync narrowing
