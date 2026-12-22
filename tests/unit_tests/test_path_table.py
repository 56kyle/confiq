"""Unit tests pinning the schema path-table builder (`confiq.adapter._path_table`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Annotated
from typing import Optional

import pytest
import typing_extensions
from pydantic import BaseModel
from pydantic import Secret
from pydantic import SecretBytes
from pydantic import SecretStr

from confiq import SchemalessConfig
from confiq._field import ConfigField
from confiq.adapter._path_table import NestedSchema
from confiq.adapter._path_table import _unwrap_field_type
from confiq.adapter._path_table import build_path_table
from confiq.adapter._path_table import is_secret_value
from confiq.adapter._path_table import iter_nested_schemas
from confiq.adapter._path_table import secret_paths
from confiq.exceptions import SchemaError


def _strip(value: str) -> str:
    return value.strip()


_TOKEN_FIELD = ConfigField(parser=_strip)


if TYPE_CHECKING:
    from confiq._types import FieldAnnotations


class PydanticEndpoint(BaseModel):
    host: str
    port: int


class PydanticSettings(BaseModel):
    debug: bool
    database: PydanticEndpoint
    token: Annotated[str, _TOKEN_FIELD]
    replicas: list[PydanticEndpoint]
    fallback: Optional[PydanticEndpoint]


@dataclass
class DataclassEndpoint:
    host: str
    port: int


@dataclass
class DataclassSettings:
    debug: bool
    database: DataclassEndpoint
    token: Annotated[str, _TOKEN_FIELD]
    replicas: list[DataclassEndpoint]
    fallback: Optional[DataclassEndpoint]


class TypedDictEndpoint(typing_extensions.TypedDict):
    host: str
    port: int


class TypedDictSettings(typing_extensions.TypedDict):
    debug: bool
    database: TypedDictEndpoint
    token: Annotated[str, _TOKEN_FIELD]
    replicas: list[TypedDictEndpoint]
    fallback: Optional[TypedDictEndpoint]


ALL_KINDS = [
    pytest.param(PydanticSettings, id="pydantic"),
    pytest.param(DataclassSettings, id="stdlib dataclass"),
    pytest.param(TypedDictSettings, id="TypedDict"),
]


def _config_fields(extras: tuple[object, ...]) -> list[ConfigField]:
    return [extra for extra in extras if isinstance(extra, ConfigField)]


def _is_leaf(path: str, table: FieldAnnotations) -> bool:
    prefix = f"{path}."
    return not any(other.startswith(prefix) for other in table)


@pytest.mark.parametrize("schema", ALL_KINDS)
def test_build_path_table_with_nested_field_produces_dotted_paths(schema: type[object]) -> None:
    table = build_path_table(schema)

    assert "database.host" in table
    assert "database.port" in table


@pytest.mark.parametrize("schema", ALL_KINDS)
def test_build_path_table_includes_intermediate_nested_node(schema: type[object]) -> None:
    table = build_path_table(schema)

    assert "database" in table


def test_build_path_table_leaf_is_recoverable_by_prefix() -> None:
    table = build_path_table(PydanticSettings)

    assert _is_leaf("database.host", table)
    assert not _is_leaf("database", table)


@pytest.mark.parametrize("schema", ALL_KINDS)
def test_build_path_table_captures_config_field_extra(schema: type[object]) -> None:
    table = build_path_table(schema)

    assert isinstance(table["token"], tuple)
    assert _config_fields(table["token"]) == [_TOKEN_FIELD]


@pytest.mark.parametrize("schema", ALL_KINDS)
def test_build_path_table_with_list_of_models_stops_at_field_leaf(schema: type[object]) -> None:
    table = build_path_table(schema)

    assert "replicas" in table
    assert not any(path.startswith("replicas.") for path in table)


@pytest.mark.parametrize("schema", ALL_KINDS)
def test_build_path_table_with_optional_model_stops_at_field_leaf(schema: type[object]) -> None:
    table = build_path_table(schema)

    assert "fallback" in table
    assert not any(path.startswith("fallback.") for path in table)


class CrossFamilyLeaf(typing_extensions.TypedDict):
    value: str


@dataclass
class CrossFamilyMid:
    leaf: CrossFamilyLeaf
    count: int


class CrossFamilyRoot(BaseModel):
    mid: CrossFamilyMid
    top: str


def test_build_path_table_with_cross_family_nesting_resolves_deep_paths() -> None:
    table = build_path_table(CrossFamilyRoot)

    assert "mid" in table
    assert "mid.leaf" in table
    assert "mid.leaf.value" in table
    assert "mid.count" in table
    assert "top" in table


class OptionalNestedLeaf(typing_extensions.TypedDict):
    host: str
    port: int


class NotRequiredNestedSettings(typing_extensions.TypedDict):
    sub: typing_extensions.NotRequired[OptionalNestedLeaf]


def test_build_path_table_with_not_required_nested_schema_recurses() -> None:
    table = build_path_table(NotRequiredNestedSettings)

    assert "sub" in table
    assert "sub.host" in table
    assert "sub.port" in table


class MixedWrapSettings(typing_extensions.TypedDict):
    not_required_then_annotated: typing_extensions.NotRequired[Annotated[int, _TOKEN_FIELD]]
    annotated_then_not_required: Annotated[typing_extensions.NotRequired[int], ConfigField()]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param("not_required_then_annotated", _TOKEN_FIELD, id="NotRequired[Annotated]"),
        pytest.param("annotated_then_not_required", ConfigField(), id="Annotated[NotRequired]"),
    ],
)
def test_build_path_table_with_mixed_wrap_order_preserves_config_field(path: str, expected: ConfigField) -> None:
    table = build_path_table(MixedWrapSettings)

    assert _config_fields(table[path]) == [expected]


@dataclass
class DanglingDataclass:
    value: "DoesNotExist"  # pyright: ignore[reportUndefinedVariable]  # noqa: F821  # dangling ref is the subject under test


class DanglingTypedDict(typing_extensions.TypedDict):
    value: "AlsoDoesNotExist"  # pyright: ignore[reportUndefinedVariable]  # noqa: F821  # dangling ref is the subject under test


@pytest.mark.parametrize(
    "schema",
    [
        pytest.param(DanglingDataclass, id="stdlib dataclass"),
        pytest.param(DanglingTypedDict, id="TypedDict"),
    ],
)
def test_build_path_table_with_unresolvable_forward_ref_raises_schema_error(schema: type[object]) -> None:
    with pytest.raises(SchemaError) as exc_info:
        build_path_table(schema)

    assert not isinstance(exc_info.value, NameError)


class _SecretNested(BaseModel):
    password: SecretStr
    raw_key: SecretBytes
    pin: Secret[int]
    optional_token: Optional[SecretStr] = None
    plain: str = "visible"


class _SecretPydanticRoot(BaseModel):
    db: _SecretNested
    api_key: Annotated[SecretStr, _TOKEN_FIELD]


@dataclass
class _SecretDataclassRoot:
    db: _SecretNested
    token: SecretStr | None = None


class _SecretTypedDictRoot(typing_extensions.TypedDict):
    token: typing_extensions.NotRequired[SecretStr]
    pin: Secret[int]
    plain: str


def test_secret_paths_detects_all_pydantic_secret_variants_recursively() -> None:
    found = secret_paths(_SecretPydanticRoot)

    assert found == {"db.password", "db.raw_key", "db.pin", "db.optional_token", "api_key"}


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        pytest.param(
            _SecretDataclassRoot,
            {"db.password", "db.raw_key", "db.pin", "db.optional_token", "token"},
            id="dataclass",
        ),
        pytest.param(_SecretTypedDictRoot, {"token", "pin"}, id="TypedDict"),
    ],
)
def test_secret_paths_with_schema_kind(schema: type[object], expected: set[str]) -> None:
    assert secret_paths(schema) == expected


class _CustomNonSchema:
    pass


@pytest.mark.parametrize(
    "schema",
    [
        pytest.param(SchemalessConfig, id="schemaless"),
        pytest.param(_CustomNonSchema, id="custom-non-builtin"),
    ],
)
def test_secret_paths_with_non_builtin_returns_empty(schema: type[object]) -> None:
    assert secret_paths(schema) == frozenset()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(SecretStr("x"), True, id="SecretStr"),
        pytest.param(SecretBytes(b"x"), True, id="SecretBytes"),
        pytest.param(Secret(42), True, id="Secret-generic"),
        pytest.param("plain", False, id="str"),
        pytest.param(None, False, id="none"),
    ],
)
def test_is_secret_value_with_axis(value: object, expected: bool) -> None:
    assert is_secret_value(value) is expected


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        pytest.param(
            CrossFamilyRoot,
            [NestedSchema("mid", CrossFamilyMid), NestedSchema("mid.leaf", CrossFamilyLeaf)],
            id="cross-family",
        ),
        pytest.param(
            PydanticSettings,
            [NestedSchema("database", PydanticEndpoint)],
            id="stops-at-collections-and-unions",
        ),
    ],
)
def test_iter_nested_schemas_with_schema(
    schema: type[object],
    expected: list[NestedSchema],
) -> None:
    assert list(iter_nested_schemas(schema)) == expected


@dataclass
class _DirectCyclicNode:
    name: str
    child: _DirectCyclicNode


def test_build_path_table_with_self_referential_schema_terminates() -> None:
    table = build_path_table(_DirectCyclicNode)

    assert set(table) == {"name", "child"}


class _SharedEndpoint(BaseModel):
    host: str


class _DiamondSettings(BaseModel):
    primary: _SharedEndpoint
    replica: _SharedEndpoint


def test_build_path_table_with_diamond_schema_expands_both_branches() -> None:
    table = build_path_table(_DiamondSettings)

    assert set(table) == {"primary", "primary.host", "replica", "replica.host"}
    assert list(iter_nested_schemas(_DiamondSettings)) == [
        NestedSchema("primary", _SharedEndpoint),
        NestedSchema("replica", _SharedEndpoint),
    ]


def test_iter_nested_schemas_with_non_schema_type_yields_nothing() -> None:
    assert list(iter_nested_schemas(int)) == []


def test__unwrap_field_type_with_bare_not_required_returns_without_index_error() -> None:
    unwrapped = _unwrap_field_type(typing_extensions.NotRequired)

    assert unwrapped.field_type is typing_extensions.NotRequired
    assert unwrapped.extras == ()


def test__unwrap_field_type_preserves_inner_to_outer_annotated_extras_order() -> None:
    nested = Annotated[Annotated[int, "inner"], "outer"]

    unwrapped = _unwrap_field_type(nested)

    assert unwrapped.field_type is int
    assert unwrapped.extras == ("inner", "outer")
