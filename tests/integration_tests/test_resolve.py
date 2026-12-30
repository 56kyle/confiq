"""Integration tests pinning the assembled Stage 4 sync resolver (`confiq._resolve.resolve`)."""

from __future__ import annotations

from typing import Annotated
from typing import ClassVar

import pytest
import typing_extensions
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Secret
from pydantic import SecretStr
from pydantic import field_validator
from pydantic import model_validator

from confiq import EnvSource
from confiq import MemorySource
from confiq._field import ConfigField
from confiq._resolve import resolve
from confiq._schemaless import SchemalessConfig
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import MissingConfigError
from tests.helpers import DbConfig
from tests.helpers import SinglePort


class NestedAppConfig(BaseModel):
    name: str
    db: DbConfig


class DbWrapper(BaseModel):
    db: DbConfig


class TwoInts(BaseModel):
    a: int
    b: int


class CoercedPort(BaseModel):
    port: Annotated[int, ConfigField(parser=int)]


class TwoCoerced(BaseModel):
    a: Annotated[int, ConfigField(parser=int)]
    b: Annotated[int, ConfigField(parser=int)]


class SecretTypedDictSchema(typing_extensions.TypedDict):
    token: SecretStr


class SecretPinSchema(BaseModel):
    pin: Secret[int]


def _raising_secret_parser(raw: str) -> str:
    raise ValueError(f"bad secret value: {raw}")


class SecretParsedSchema(BaseModel):
    token: Annotated[SecretStr, ConfigField(parser=_raising_secret_parser)]


class SecretSiblingSchema(BaseModel):
    token: SecretStr
    required_host: str


class SecretModelValidatorSchema(BaseModel):
    token: SecretStr
    host: str

    @model_validator(mode="after")
    def _reject_host(self) -> SecretModelValidatorSchema:
        if self.host == "forbidden":
            raise ValueError("forbidden host")
        return self


class EnvAliasSchema(BaseModel):
    url: str


class StrictDbWrapper(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    db: DbConfig


class FlatSecretAndPortSchema(BaseModel):
    token: SecretStr
    port: int


class LeakySecretValidatorSchema(BaseModel):
    token: SecretStr

    @field_validator("token", mode="before")
    @classmethod
    def _reject_leaking_input(cls, value: object) -> object:
        raise ValueError(f"rejected secret input: {value!r}")


def test_resolve_with_single_source_returns_validated_instance() -> None:
    result = resolve(DbConfig, [MemorySource({"host": "localhost", "port": 5432})])

    assert isinstance(result, DbConfig)
    assert result.host == "localhost"
    assert result.port == 5432


def test_resolve_with_multiple_sources_lets_higher_index_win_on_collision() -> None:
    low = MemorySource({"port": 1}, name="low")
    high = MemorySource({"port": 2}, name="high")

    result = resolve(SinglePort, [low, high])

    assert isinstance(result, SinglePort)
    assert result.port == 2


def test_resolve_with_nested_sources_deep_merges_rather_than_replaces() -> None:
    host_source = MemorySource({"db": {"host": "a-host"}}, name="host-src")
    port_source = MemorySource({"db": {"port": 5432}}, name="port-src")

    result = resolve(DbWrapper, [host_source, port_source])

    assert isinstance(result, DbWrapper)
    assert result.db.host == "a-host"
    assert result.db.port == 5432


def test_resolve_with_mismatched_profile_excludes_profiled_source() -> None:
    base = MemorySource({"port": 1}, name="base")
    profiled = MemorySource({"port": 99}, name="prod-src", profile="prod")

    result = resolve(SinglePort, [base, profiled], profile="dev")

    assert isinstance(result, SinglePort)
    assert result.port == 1


def test_resolve_with_matching_profile_includes_profiled_source() -> None:
    base = MemorySource({"port": 1}, name="base")
    profiled = MemorySource({"port": 99}, name="prod-src", profile="prod")

    result = resolve(SinglePort, [base, profiled], profile="prod")

    assert isinstance(result, SinglePort)
    assert result.port == 99


def test_resolve_applies_parser_coercion_before_validation() -> None:
    result = resolve(CoercedPort, [MemorySource({"port": "8080"})])

    assert isinstance(result, CoercedPort)
    assert result.port == 8080


def test_resolve_with_schemaless_config_returns_schemaless_config() -> None:
    result = resolve(SchemalessConfig, [MemorySource({"service": {"port": 5432}})])

    assert isinstance(result, SchemalessConfig)
    assert result["service"]["port"] == 5432


def test_resolve_with_invalid_field_raises_validation_error_naming_field_and_source() -> None:
    source = MemorySource({"host": "localhost", "port": "not-a-port"}, name="primary")

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(DbConfig, [source])

    error = exc_info.value
    assert error.field_path == "port"
    assert error.sources == ("primary",)
    assert "port" in str(error)
    assert "primary" in str(error)


def test_resolve_with_two_invalid_fields_aggregates_into_one_error() -> None:
    source = MemorySource({"a": "x", "b": "y"}, name="src")

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(TwoInts, [source])

    field_paths = {context.field_path for context in exc_info.value.contexts}
    assert field_paths == {"a", "b"}


def test_resolve_with_all_fields_missing_raises_missing_config_error() -> None:
    with pytest.raises(MissingConfigError) as exc_info:
        resolve(TwoInts, [MemorySource({}, name="empty")])

    field_paths = {context.field_path for context in exc_info.value.contexts}
    assert field_paths == {"a", "b"}
    assert "(from )" not in str(exc_info.value)
    assert "Field required" in str(exc_info.value)


def test_resolve_with_mixed_missing_and_invalid_raises_validation_error() -> None:
    source = MemorySource({"a": "not-an-int"}, name="src")

    with pytest.raises(ConfigValidationError):
        resolve(TwoInts, [source])


def test_resolve_with_typeddict_secret_str_loads_and_masks_repr() -> None:
    result = resolve(SecretTypedDictSchema, [MemorySource({"token": "s3cret"})])

    assert isinstance(result, dict)
    assert isinstance(result["token"], SecretStr)
    assert result["token"].get_secret_value() == "s3cret"
    assert "s3cret" not in repr(result)


def test_resolve_with_invalid_secret_field_withholds_raw_original_error() -> None:
    bad_input = "not-a-pin-value"

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(SecretPinSchema, [MemorySource({"pin": bad_input}, name="env:APP")])

    error = exc_info.value
    assert error.field_path == "pin"
    assert error.sources == ("env:APP",)
    assert error.original is None
    assert error.__cause__ is None
    assert bad_input not in str(error)


def test_resolve_with_raising_parser_on_secret_field_withholds_raw_original_error() -> None:
    bad_input = "leaky-input-value"

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(SecretParsedSchema, [MemorySource({"token": bad_input}, name="env:APP")])

    error = exc_info.value
    assert error.field_path == "token"
    assert error.original is None
    assert error.__cause__ is None
    assert bad_input not in str(error)
    assert "redacted" in str(error)


def test_resolve_with_model_validator_failure_on_secret_model_withholds_original_and_keeps_message() -> None:
    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(
            SecretModelValidatorSchema,
            [MemorySource({"token": "top-secret-pw", "host": "forbidden"}, name="env:APP")],
        )

    error = exc_info.value
    assert error.original is None
    assert error.__cause__ is None
    assert "top-secret-pw" not in str(error)
    assert "(from )" not in str(error)
    assert "forbidden host" in str(error)
    assert "forbidden host" in error.contexts[0].message


def test_resolve_with_sibling_type_error_on_secret_model_keeps_safe_message_without_secret() -> None:
    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(
            FlatSecretAndPortSchema,
            [MemorySource({"token": "top-secret-pw", "port": "not-an-int"}, name="env:APP")],
        )

    error = exc_info.value
    assert error.field_path == "port"
    assert error.sources == ("env:APP",)
    assert error.original is None
    assert error.__cause__ is None
    assert "top-secret-pw" not in str(error)
    assert "valid integer" in str(error)


def test_resolve_with_extra_forbidden_section_typo_attributes_descendant_source() -> None:
    source = MemorySource(
        {"db": {"host": "localhost", "port": 5432}, "databse": {"host": "prod"}}, name="file:app.toml"
    )

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(StrictDbWrapper, [source])

    error = exc_info.value
    assert error.field_path == "databse"
    assert error.sources == ("file:app.toml",)
    assert "(from )" not in str(error)
    assert "Extra inputs are not permitted" in str(error)


def test_resolve_with_leaky_custom_validator_on_secret_field_redacts_message() -> None:
    bad_input = "super-sensitive-value-999"

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(LeakySecretValidatorSchema, [MemorySource({"token": bad_input}, name="env:APP")])

    error = exc_info.value
    assert error.field_path == "token"
    assert error.original is None
    assert error.__cause__ is None
    assert bad_input not in str(error)
    assert "redacted" in str(error)


def test_resolve_with_missing_sibling_on_secret_model_suppresses_validation_cause() -> None:
    with pytest.raises(MissingConfigError) as exc_info:
        resolve(SecretSiblingSchema, [MemorySource({"token": "top-secret-pw"}, name="env:APP")])

    assert exc_info.value.field_path == "required_host"
    assert exc_info.value.__cause__ is None


def test_resolve_schemaless_with_env_aliases_skips_target_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")

    result = resolve(SchemalessConfig, [EnvSource("APP", aliases={"database.url": "DATABASE_URL"})])

    assert isinstance(result, SchemalessConfig)
    assert result["database"]["url"] == "postgres://x"


def test_resolve_with_env_alias_populates_field_from_named_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://x")

    result = resolve(EnvAliasSchema, [EnvSource("APP", aliases={"url": "DATABASE_URL"})])

    assert isinstance(result, EnvAliasSchema)
    assert result.url == "postgres://x"


def test_resolve_with_raising_parser_folds_into_validation_error_naming_source() -> None:
    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(CoercedPort, [MemorySource({"port": "notanint"}, name="primary")])

    error = exc_info.value
    assert error.field_path == "port"
    assert error.sources == ("primary",)
    assert "primary" in str(error)
    assert "invalid literal" in str(error)
    assert isinstance(error.original, ValueError)
    assert error.__cause__ is error.original


def test_resolve_with_two_raising_parsers_aggregates_into_one_error() -> None:
    source = MemorySource({"a": "notanint", "b": "alsobad"}, name="src")

    with pytest.raises(ConfigValidationError) as exc_info:
        resolve(TwoCoerced, [source])

    contexts = exc_info.value.contexts
    assert len(contexts) == 2
    assert {context.field_path for context in contexts} == {"a", "b"}
    assert all(context.sources == ("src",) for context in contexts)
