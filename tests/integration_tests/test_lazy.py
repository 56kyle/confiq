"""Integration tests pinning the ambient proxy (`confiq.LazyConfig` + `_LazyProxy`).

These drive real bind()/bind_spec()/bind_value()/bound_to() plus the per-handle
LazyConfig.override() snapshot overlay (ADR 0031, 0059, 0063, 0064): a nested read under
an override proves the merge is applied through the whole snapshot, not just the first hop.
Async override paths run via asyncio.run inside sync tests, matching the repo convention
(no pytest-asyncio).
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import gc
import re
from contextlib import AbstractAsyncContextManager
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Annotated

import pytest
from pydantic import BaseModel
from pydantic import Secret
from pydantic import SecretStr
from pydantic import TypeAdapter
from typing_extensions import TypedDict
from typing_extensions import assert_type

from confiq import ArgparseSource
from confiq import ConfigField
from confiq import FileSource
from confiq import LazyConfig
from confiq import MemorySource
from confiq import OverrideScope
from confiq import ResolutionSpec
from confiq import SchemalessConfig
from confiq import UnboundConfigError
from confiq import load
from confiq._lazy import _NOT_BOUND_MESSAGE
from confiq._lazy import _REENTRANT_OVERRIDE_MESSAGE
from confiq._lazy import _UNSUPPORTED_SCHEMA_MESSAGE
from confiq._resolve import _REDACTED_ERROR_MESSAGE
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ConfiqError
from confiq.exceptions import SchemaError
from confiq.plugins import hookimpl
from tests.helpers import AsyncMemorySource
from tests.helpers import DbConfig


if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any


class AppConfig(BaseModel):
    database: DbConfig
    name: str


_BASE_DATA: dict[str, Any] = {
    "database": {"host": "base-host", "port": 5432},
    "name": "base-name",
}


def _make_lazy() -> LazyConfig[AppConfig]:
    return LazyConfig(AppConfig, [MemorySource(_BASE_DATA)])


def _bound_lazy() -> LazyConfig[AppConfig]:
    lazy = _make_lazy()
    lazy.bind()
    return lazy


def test_value_returns_a_stable_proxy_that_does_not_raise_before_bind() -> None:
    lazy = _make_lazy()

    first = lazy.value
    second = lazy.value

    assert first is second


def test_from_spec_accepts_resolution_spec_positionally_and_by_keyword() -> None:
    spec = ResolutionSpec(AppConfig, [MemorySource(_BASE_DATA)])
    positional: LazyConfig[AppConfig] = LazyConfig.from_spec(spec)
    keyword: LazyConfig[AppConfig] = LazyConfig.from_spec(spec=spec)

    positional.bind()
    keyword.bind()

    assert positional.value.database.host == "base-host"
    assert positional.value.name == "base-name"
    assert keyword.value.database.host == "base-host"
    assert keyword.value.name == "base-name"


def test_from_spec_refuses_schemaless_spec_upfront() -> None:
    spec = ResolutionSpec.schemaless([MemorySource(_BASE_DATA)])

    with pytest.raises(SchemaError, match=re.escape(_UNSUPPORTED_SCHEMA_MESSAGE)):
        _ = LazyConfig.from_spec(spec)


class _TypedDictConfig(TypedDict):
    name: str


def test_from_spec_refuses_typed_dict_spec_upfront() -> None:
    spec = ResolutionSpec(_TypedDictConfig, [MemorySource({"name": "x"})])

    with pytest.raises(SchemaError, match=re.escape(_UNSUPPORTED_SCHEMA_MESSAGE)):
        _ = LazyConfig.from_spec(spec)


def test_from_spec_refuses_pydantic_model_class_and_non_spec_inputs() -> None:
    with pytest.raises(TypeError, match=r"LazyConfig\.from_spec\(\) expected a ResolutionSpec, got class AppConfig"):
        _ = LazyConfig.from_spec(AppConfig)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard
    with pytest.raises(TypeError, match=r"LazyConfig\.from_spec\(\) expected a ResolutionSpec, got str"):
        _ = LazyConfig.from_spec("not-a-spec")  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_constructor_refuses_schemaless_config_upfront() -> None:
    with pytest.raises(SchemaError, match=re.escape(_UNSUPPORTED_SCHEMA_MESSAGE)):
        LazyConfig(SchemalessConfig, [MemorySource(_BASE_DATA)])


@pytest.mark.parametrize(
    ("bad_schema", "expected_type_name"),
    [
        pytest.param(ResolutionSpec(AppConfig, [MemorySource(_BASE_DATA)]), "ResolutionSpec", id="spec-instance"),
        pytest.param(None, "None", id="none"),
    ],
)
def test_constructor_refuses_non_type_schema_upfront(bad_schema: object, expected_type_name: str) -> None:
    with pytest.raises(TypeError, match=f"LazyConfig expected a schema type, got {expected_type_name}"):
        LazyConfig(bad_schema, [MemorySource(_BASE_DATA)])  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_constructor_refuses_typed_dict_schema_upfront() -> None:
    with pytest.raises(SchemaError, match=re.escape(_UNSUPPORTED_SCHEMA_MESSAGE)):
        LazyConfig(_TypedDictConfig, [MemorySource({"name": "x"})])


def test_from_spec_preserves_profile_and_plugins() -> None:
    seen_schemas: list[object] = []

    class _SpyPlugin:
        @hookimpl
        def confiq_get_schema_adapter(self, schema: type[Any]) -> None:
            seen_schemas.append(schema)

    spec = ResolutionSpec(
        AppConfig,
        [
            MemorySource(_BASE_DATA),
            MemorySource({"name": "prod-name"}, profile="prod"),
            MemorySource({"name": "dev-name"}, profile="dev"),
        ],
        profile="prod",
        plugins=(_SpyPlugin(),),
    )
    lazy: LazyConfig[AppConfig] = LazyConfig.from_spec(spec)

    lazy.bind()

    assert lazy.value.name == "prod-name"
    assert AppConfig in seen_schemas


def test_bind_and_bind_spec_reject_async_only_spec_pointing_to_bind_value() -> None:
    async_spec = ResolutionSpec(AppConfig, [AsyncMemorySource(_BASE_DATA, name="vault")])
    lazy: LazyConfig[AppConfig] = LazyConfig.from_spec(async_spec)

    with pytest.raises(AsyncRequiredError, match=r"vault.*bound synchronously.*bind_value\(await spec\.load_async\(\)\)"):
        lazy.bind()

    with pytest.raises(AsyncRequiredError, match=r"vault.*bound synchronously.*bind_value\(await spec\.load_async\(\)\)"):
        lazy.bind_spec(async_spec)

    lazy.bind_value(asyncio.run(async_spec.load_async()))
    assert lazy.value.database.host == "base-host"


def test_bind_and_bind_spec_skip_profile_excluded_async_source() -> None:
    base = MemorySource(_BASE_DATA, name="base")
    dev_async = AsyncMemorySource({"name": "dev-async"}, name="dev-vault", profile="dev")
    prod_spec = ResolutionSpec(AppConfig, [base, dev_async], profile="prod")
    dev_spec = ResolutionSpec(AppConfig, [base, dev_async], profile="dev")

    lazy = LazyConfig.from_spec(prod_spec)
    lazy.bind()
    assert lazy.value.name == "base-name"

    lazy.bind_spec(ResolutionSpec(AppConfig, [base, dev_async]))
    assert lazy.value.name == "base-name"

    with pytest.raises(AsyncRequiredError, match=r"dev-vault.*bound synchronously.*bind_value\(await spec\.load_async\(\)\)"):
        lazy.bind_spec(dev_spec)


def test_bind_spec_refuses_non_resolution_spec_input() -> None:
    lazy = _make_lazy()

    with pytest.raises(TypeError, match=r"LazyConfig\.bind_spec\(\) expected a ResolutionSpec, got class AppConfig"):
        lazy.bind_spec(AppConfig)  # pyright: ignore[reportArgumentType]  # exercising runtime boundary guard


def test_constructor_forwards_profile() -> None:
    lazy = LazyConfig(
        AppConfig,
        [
            MemorySource(_BASE_DATA),
            MemorySource({"name": "prod-name"}, profile="prod"),
            MemorySource({"name": "dev-name"}, profile="dev"),
        ],
        profile="prod",
    )
    lazy.bind()
    assert lazy.value.name == "prod-name"


def test_deref_before_bind_raises_the_not_bound_error() -> None:
    lazy = _make_lazy()
    config = lazy.value

    assert hasattr(config, "name") is False
    assert getattr(config, "name", "fallback") == "fallback"
    with pytest.raises(UnboundConfigError, match=re.escape(_NOT_BOUND_MESSAGE)) as exc_info:
        _ = config.name

    assert isinstance(exc_info.value, ConfiqError)
    assert isinstance(exc_info.value, AttributeError)


def test_nested_read_after_bind_returns_the_base_value() -> None:
    config = _bound_lazy().value

    assert config.database.host == "base-host"
    assert config.name == "base-name"


def test_nested_read_under_override_reflects_the_override_and_merges_siblings() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    with lazy.override({"database": {"host": "overridden-host"}}):
        assert config.database.host == "overridden-host"
        assert config.database.port == 5432
        assert config.name == "base-name"


def test_override_is_validated_once_per_install(monkeypatch: pytest.MonkeyPatch) -> None:
    lazy = _bound_lazy()
    config = lazy.value
    calls: list[Mapping[str, Any]] = []
    assert lazy._state is not None
    original = lazy._state.adapter.validate

    def _counting(data: Mapping[str, Any]) -> AppConfig:
        calls.append(data)
        return original(data)  # pyright: ignore[reportAny]

    monkeypatch.setattr(lazy._state.adapter, "validate", _counting)

    with lazy.override({"database": {"host": "overridden-host"}}):
        assert len(calls) == 1
        _ = config.database.host
        _ = config.name

    assert len(calls) == 1


def test_invalid_override_raises_validation_error_eagerly_on_enter_without_leaking_scope() -> None:
    lazy = _bound_lazy()
    scope = lazy.override({"database": {"port": "not-a-port"}})

    with pytest.raises(ConfigValidationError) as exc_info, scope:
        raise AssertionError("override block body must not execute when eager validation fails")

    error = exc_info.value
    assert error.sources == ("override",)
    assert error.field_path == "database.port"
    assert lazy.value.database.port == 5432
    assert lazy.value.database.host == "base-host"


def test_override_entered_while_unbound_defers_validation_until_bound_dereference() -> None:
    lazy = _make_lazy()
    base = AppConfig(database=DbConfig(host="base-host", port=5432), name="base")
    with lazy.override({"database.host": "pre-bound-host"}), lazy.bound_to(base):
        assert lazy.value.database.host == "pre-bound-host"

    with lazy.override({"database.port": "not-a-port"}), lazy.bound_to(base):
        pass

    with (
        lazy.override({"database.port": "not-a-port"}),
        lazy.bound_to(base),
        pytest.raises(ConfigValidationError) as exc_info,
    ):
        _ = lazy.value.database.port

    assert exc_info.value.field_path == "database.port"


def test_failed_nested_override_preserves_outer_override_scope() -> None:
    lazy = _bound_lazy()
    with lazy.override({"database.host": "outer-host"}):
        with pytest.raises(ConfigValidationError), lazy.override({"database.port": "not-a-port"}):
            raise AssertionError("inner body must not execute on invalid override")
        assert lazy.value.database.host == "outer-host"
        assert lazy.value.database.port == 5432

    assert lazy.value.database.host == "base-host"


def test_invalid_async_override_raises_eagerly_on_aenter_without_leaking_scope() -> None:
    lazy = _bound_lazy()

    async def scenario() -> None:
        with pytest.raises(ConfigValidationError):
            async with lazy.override({"database.port": "not-a-port"}):
                raise AssertionError("async body must not execute on invalid override")
        assert lazy.value.database.port == 5432

    asyncio.run(scenario())


def test_isinstance_forwards_to_the_bound_type_but_identity_does_not() -> None:
    config = _bound_lazy().value

    assert isinstance(config, AppConfig)
    assert type(config) is not AppConfig


def test_reset_clears_the_cache_and_reverts_to_not_bound() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    with lazy.override({"database": {"host": "overridden-host"}}):
        _ = config.database.host
        assert lazy._state is not None
        assert len(lazy._state.override_cache) == 1
        lazy.reset()

    assert lazy._state is None
    with pytest.raises(AttributeError, match=re.escape(_NOT_BOUND_MESSAGE)):
        _ = config.name


def test_override_cache_evicts_entries_when_override_exits() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    for index in range(5):
        with lazy.override({"database": {"host": f"host-{index}"}}):
            assert config.database.host == f"host-{index}"

    _ = gc.collect()
    assert lazy._state is not None
    assert len(lazy._state.override_cache) == 0


def test_override_isolates_from_external_mutation_before_first_read() -> None:
    lazy = _bound_lazy()
    config = lazy.value
    raw: dict[str, Any] = {"database": {"host": "first-host"}}

    scope = lazy.override(raw)
    raw["database"]["host"] = "mutated-before-enter"
    with scope:
        raw["database"]["host"] = "mutated-during-block"
        assert config.database.host == "first-host"


def test_failed_rebind_leaves_prior_bound_state_intact() -> None:
    bad_spec = ResolutionSpec(AppConfig, [MemorySource({"database": {"host": "x", "port": "nope"}, "name": "n"})])
    lazy = _bound_lazy()

    with pytest.raises(ConfigValidationError):
        lazy.bind_spec(bad_spec)

    assert lazy.bound is True
    assert lazy.value.database.host == "base-host"


def test_async_override_flows_through_the_proxy_identically() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    async def scenario() -> str:
        async with lazy.override({"database": {"host": "async-host"}}):
            return config.database.host

    assert asyncio.run(scenario()) == "async-host"
    assert config.database.host == "base-host"


def test_probe_on_unbound_proxy_degrades_but_direct_read_still_raises() -> None:
    sentinel = object()
    config = _make_lazy().value

    assert hasattr(config, "anything") is False
    assert getattr(config, "anything", sentinel) is sentinel
    with pytest.raises(AttributeError, match=re.escape(_NOT_BOUND_MESSAGE)):
        _ = config.name


def test_probe_on_bound_proxy_does_not_mask_the_real_read() -> None:
    config = _bound_lazy().value

    assert hasattr(config, "name") is True
    assert getattr(config, "name", None) == "base-name"


def test_setattr_on_proxy_is_refused_and_leaves_the_bound_read_intact() -> None:
    config = _bound_lazy().value

    with pytest.raises(AttributeError, match="read-only"):
        config.name = "mutated"

    assert config.name == "base-name"


def test_deepcopy_of_proxy_is_refused() -> None:
    bound = _bound_lazy().value
    unbound = _make_lazy().value

    with pytest.raises(TypeError, match="not copyable"):
        copy.deepcopy(bound)
    with pytest.raises(TypeError, match="not copyable"):
        copy.deepcopy(unbound)


def test_copy_of_proxy_is_refused() -> None:
    bound = _bound_lazy().value
    unbound = _make_lazy().value

    with pytest.raises(TypeError, match="not copyable"):
        copy.copy(bound)
    with pytest.raises(TypeError, match="not copyable"):
        copy.copy(unbound)


def test_bind_appends_extra_sources_at_highest_precedence() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-host", dest="database_host", default=argparse.SUPPRESS)
    namespace = parser.parse_args(["--database-host", "cli-host"])

    lazy = _make_lazy()
    lazy.bind(MemorySource({"name": "override-name"}), ArgparseSource(namespace))

    assert lazy.value.database.host == "cli-host"
    assert lazy.value.database.port == 5432
    assert lazy.value.name == "override-name"


def test_deref_while_unbound_even_under_override_raises_not_bound_error() -> None:
    lazy = _make_lazy()
    config = lazy.value

    with lazy.override({"name": "overridden"}), pytest.raises(UnboundConfigError, match=re.escape(_NOT_BOUND_MESSAGE)):
        _ = config.name


class _SecretAppConfig(BaseModel):
    pin: Secret[int]
    api_key: SecretStr = SecretStr("initial-secret")
    debug: bool = False


def test_bind_value_bypasses_production_sources_and_supports_overrides() -> None:
    lazy = LazyConfig(_SecretAppConfig, [FileSource("/nonexistent/required/prod.toml", required=True)])
    test_value = _SecretAppConfig(pin=Secret(4242), api_key=SecretStr("test-secret"))

    lazy.bind_value(test_value)

    assert lazy.bound is True
    assert lazy.value.pin.get_secret_value() == 4242
    with lazy.override({"debug": True}):
        assert lazy.value.debug is True
        assert lazy.value.api_key.get_secret_value() == "test-secret"


def test_bound_to_value_restores_prior_state_and_supports_nesting() -> None:
    lazy = LazyConfig(AppConfig, [FileSource("/nonexistent/required/prod.toml", required=True)])
    outer = AppConfig(database=DbConfig(host="outer-host", port=5432), name="outer")
    inner = AppConfig(database=DbConfig(host="inner-host", port=5433), name="inner")

    assert lazy.bound is False
    with lazy.bound_to(outer):
        assert lazy.value.name == "outer"
        with lazy.bound_to(inner):
            assert lazy.value.name == "inner"
            assert lazy.value.database.port == 5433
        assert lazy.value.name == "outer"
    assert lazy.bound is False


def test_bound_to_spec_restores_prior_state_after_exception() -> None:
    lazy = _bound_lazy()
    override_spec = ResolutionSpec(
        AppConfig,
        [MemorySource({"database": {"host": "spec-host", "port": 6432}, "name": "spec"})],
    )
    observed_host: str | None = None

    def _fail_while_bound() -> None:
        nonlocal observed_host
        with lazy.bound_to(override_spec):
            observed_host = lazy.value.database.host
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        _fail_while_bound()

    assert observed_host == "spec-host"
    assert lazy.bound is True
    assert lazy.value.database.host == "base-host"


def test_invalid_override_on_secret_field_withholds_raw_original_error() -> None:
    lazy = LazyConfig(_SecretAppConfig, [MemorySource({"pin": 1234})])
    lazy.bind()
    bad_input = "not-an-int-value"

    with pytest.raises(ConfigValidationError) as exc_info, lazy.override({"pin": bad_input}):
        raise AssertionError("body must not execute on invalid secret override")

    error = exc_info.value
    assert error.field_path == "pin"
    assert error.sources == ("override",)
    assert error.original is None
    assert error.__cause__ is None
    assert bad_input not in str(error)


def test_bind_value_secret_schema_redacts_invalid_override_error() -> None:
    lazy = LazyConfig(_SecretAppConfig, [FileSource("/nonexistent/required/prod.toml", required=True)])
    lazy.bind_value(_SecretAppConfig(pin=Secret(1234)))
    bad_input = "secret-bad-pin"

    with pytest.raises(ConfigValidationError) as exc_info, lazy.override({"pin": bad_input}):
        raise AssertionError("body must not execute on invalid secret override")

    assert exc_info.value.original is None
    assert exc_info.value.__cause__ is None
    assert bad_input not in str(exc_info.value)


class _OtherModel(BaseModel):
    title: str


@pytest.mark.parametrize(
    "bad_value",
    [
        pytest.param(_OtherModel(title="wrong"), id="other-base-model"),
        pytest.param({"database": {"host": "h", "port": 1}, "name": "n"}, id="plain-dict"),
        pytest.param("not-a-model", id="primitive"),
    ],
)
def test_bind_value_refuses_wrong_type_leaving_prior_state_intact(bad_value: object) -> None:
    lazy = _bound_lazy()

    with pytest.raises(TypeError, match="AppConfig"):
        lazy.bind_value(bad_value)  # pyright: ignore[reportArgumentType]  # exercising runtime guard

    assert lazy.bound is True
    assert lazy.value.name == "base-name"


def test_bind_spec_refuses_schemaless_and_mismatched_schema_leaving_prior_state_intact() -> None:
    lazy = _bound_lazy()
    schemaless_spec = ResolutionSpec.schemaless([MemorySource(_BASE_DATA)])
    other_spec = ResolutionSpec(_OtherModel, [MemorySource({"title": "wrong"})])

    with pytest.raises(SchemaError, match=re.escape(_UNSUPPORTED_SCHEMA_MESSAGE)):
        lazy.bind_spec(schemaless_spec)  # pyright: ignore[reportArgumentType]  # exercising runtime guard
    with pytest.raises(SchemaError, match="AppConfig"):
        lazy.bind_spec(other_spec)  # pyright: ignore[reportArgumentType]  # exercising runtime guard

    assert lazy.bound is True
    assert lazy.value.name == "base-name"


def test_bound_to_failed_spec_leaves_prior_bound_state_intact() -> None:
    lazy = _bound_lazy()
    bad_spec = ResolutionSpec(AppConfig, [MemorySource({"database": {"host": "x", "port": "nope"}, "name": "n"})])

    with pytest.raises(ConfigValidationError), lazy.bound_to(bad_spec):
        pass  # pragma: no cover

    assert lazy.bound is True
    assert lazy.value.database.host == "base-host"


@dataclass(frozen=True)
class _DataclassDb:
    host: str
    port: int


@dataclass(frozen=True)
class _DataclassApp:
    database: _DataclassDb
    name: str


def test_lazy_config_supports_dataclass_schema_with_bind_value_and_override() -> None:
    lazy = LazyConfig(_DataclassApp, [FileSource("/nonexistent/required/prod.toml", required=True)])
    base = _DataclassApp(database=_DataclassDb(host="dc-host", port=5432), name="dc-app")

    with lazy.bound_to(base):
        assert lazy.value.database.host == "dc-host"
        with lazy.override({"database": {"port": 6432}}):
            assert lazy.value.database.host == "dc-host"
            assert lazy.value.database.port == 6432
    assert lazy.bound is False


def test_repr_reflects_unbound_and_bound_state() -> None:
    lazy = _make_lazy()

    assert repr(lazy.value) == "<LazyConfig value: unbound>"
    lazy.bind()
    assert repr(lazy.value) == "<LazyConfig value: bound to AppConfig>"


class _CustomNonPydanticSchema:
    def __init__(self, host: str) -> None:
        self.host: str = host


class _CustomSchemaAdapter:
    def field_annotations(self) -> dict[str, tuple[object, ...]]:
        return {"host": ()}

    def validate(self, data: Mapping[str, Any]) -> _CustomNonPydanticSchema:
        return _CustomNonPydanticSchema(host=str(data["host"]))


class _CustomSchemaPlugin:
    @hookimpl
    def confiq_get_schema_adapter(self, schema: type[Any]) -> _CustomSchemaAdapter | None:
        if schema is _CustomNonPydanticSchema:
            return _CustomSchemaAdapter()
        return None


def test_lazy_config_wraps_non_pydantic_plugin_schema_serialization_failure_in_schema_error() -> None:
    lazy = LazyConfig(
        _CustomNonPydanticSchema,
        [MemorySource({"host": "localhost"})],
        plugins=(_CustomSchemaPlugin(),),
    )

    with pytest.raises(SchemaError, match="Pydantic-serializable"):
        lazy.bind()


def test_override_stacks_and_merges_nested_blocks_restoring_outer_on_exit() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    with lazy.override({"database.host": "outer-host", "name": "outer-name"}):
        assert config.database.host == "outer-host"
        assert config.database.port == 5432
        assert config.name == "outer-name"
        with lazy.override({"database.port": 6432, "name": "inner-name"}):
            assert config.database.host == "outer-host"
            assert config.database.port == 6432
            assert config.name == "inner-name"
        assert config.database.host == "outer-host"
        assert config.database.port == 5432
        assert config.name == "outer-name"

    assert config.database.host == "base-host"
    assert config.name == "base-name"


class _LabeledAppConfig(BaseModel):
    database: DbConfig
    labels: dict[str, str]


def test_override_expands_top_level_dotted_keys_and_preserves_literal_dots_inside_nested_mappings() -> None:
    lazy = LazyConfig(
        _LabeledAppConfig,
        [
            MemorySource(
                {
                    "database": {"host": "base-host", "port": 5432},
                    "labels": {"app.kubernetes.io/part-of": "core"},
                },
            ),
        ],
    )
    lazy.bind()

    with lazy.override({"database.host": "dotted-host", "labels": {"app.kubernetes.io/name": "api"}}):
        assert lazy.value.database.host == "dotted-host"
        assert lazy.value.database.port == 5432
        assert lazy.value.labels == {
            "app.kubernetes.io/part-of": "core",
            "app.kubernetes.io/name": "api",
        }


def test_override_is_isolated_per_handle() -> None:
    first = _bound_lazy()
    second = _bound_lazy()

    with first.override({"database.host": "first-only"}):
        assert first.value.database.host == "first-only"
        assert second.value.database.host == "base-host"


def test_load_ignores_active_lazy_override() -> None:
    lazy = _bound_lazy()

    with lazy.override({"database.host": "overridden-host"}):
        loaded = load(AppConfig, [MemorySource(_BASE_DATA)])

    assert loaded.database.host == "base-host"


def test_async_override_isolates_concurrent_tasks() -> None:
    lazy = _bound_lazy()
    config = lazy.value

    async def worker(host: str) -> tuple[str, str]:
        async with lazy.override({"database.host": host}):
            before = config.database.host
            await asyncio.sleep(0)
            after = config.database.host
            return before, after

    async def scenario() -> list[tuple[str, str]]:
        return list(await asyncio.gather(worker("task-a"), worker("task-b")))

    assert asyncio.run(scenario()) == [("task-a", "task-a"), ("task-b", "task-b")]
    assert config.database.host == "base-host"


def test_override_scope_implements_sync_and_async_context_manager_abcs() -> None:
    lazy = _bound_lazy()
    scope = lazy.override({"name": "typed"})

    assert isinstance(scope, OverrideScope)
    assert isinstance(scope, AbstractContextManager)
    assert isinstance(scope, AbstractAsyncContextManager)


def test_override_scope_refuses_nested_reentry() -> None:
    lazy = _bound_lazy()
    scope = lazy.override({"name": "reused"})

    with scope:
        assert lazy.value.name == "reused"
        with pytest.raises(RuntimeError, match=re.escape(_REENTRANT_OVERRIDE_MESSAGE)), scope:
            pass  # pragma: no cover

    assert lazy.value.name == "base-name"


def test_override_scope_allows_sequential_reuse() -> None:
    lazy = _bound_lazy()
    scope = lazy.override({"name": "reused"})

    with scope:
        assert lazy.value.name == "reused"
    with scope:
        assert lazy.value.name == "reused"

    assert lazy.value.name == "base-name"


def test_override_restores_outer_and_base_state_when_sync_exception_escapes() -> None:
    lazy = _bound_lazy()
    inner_scope = lazy.override({"name": "inner"})
    observed_inner: str | None = None

    def _enter_and_fail() -> None:
        nonlocal observed_inner
        with inner_scope:
            observed_inner = lazy.value.name
            raise RuntimeError("boom")

    with lazy.override({"name": "outer"}):
        with pytest.raises(RuntimeError, match="boom"):
            _enter_and_fail()
        assert lazy.value.name == "outer"

    assert observed_inner == "inner"
    assert lazy.value.name == "base-name"
    with inner_scope:
        assert lazy.value.name == "inner"


def test_async_override_restores_outer_and_base_state_when_exception_escapes() -> None:
    lazy = _bound_lazy()
    inner_scope = lazy.override({"name": "async-inner"})
    observed_inner: str | None = None

    async def _enter_and_fail() -> None:
        nonlocal observed_inner
        async with inner_scope:
            observed_inner = lazy.value.name
            raise RuntimeError("async-boom")

    async def scenario() -> None:
        async with lazy.override({"name": "async-outer"}):
            with pytest.raises(RuntimeError, match="async-boom"):
                await _enter_and_fail()
            assert lazy.value.name == "async-outer"

    asyncio.run(scenario())

    assert observed_inner == "async-inner"
    assert lazy.value.name == "base-name"
    with inner_scope:
        assert lazy.value.name == "async-inner"


@pytest.mark.parametrize(
    ("bad_data", "match"),
    [
        pytest.param({1: "bad"}, "mapping keys must be str", id="non-str-key"),
        pytest.param({"database..host": "bad"}, "empty path segment", id="malformed-dotted"),
        pytest.param({"database": {"host": "a"}, "database.host": "b"}, "conflicting override entries", id="conflict"),
    ],
)
def test_override_rejects_invalid_mappings_eagerly(bad_data: object, match: str) -> None:
    lazy = _bound_lazy()

    with pytest.raises(ValueError, match=match):
        _ = lazy.override(bad_data)  # pyright: ignore[reportArgumentType]  # exercising runtime guard


def test_not_bound_message_mentions_all_binding_methods() -> None:
    assert "bind()" in _NOT_BOUND_MESSAGE
    assert "bind_value()" in _NOT_BOUND_MESSAGE
    assert "bound_to()" in _NOT_BOUND_MESSAGE


def test_from_spec_infers_generic_type_without_explicit_annotation() -> None:
    spec = ResolutionSpec(AppConfig, [MemorySource(_BASE_DATA)])
    lazy = LazyConfig.from_spec(spec)
    _ = assert_type(lazy, LazyConfig[AppConfig])
    lazy.bind()

    assert lazy.value.database.host == "base-host"


def test_override_sibling_validation_error_on_secret_schema_keeps_safe_message() -> None:
    lazy = LazyConfig(_SecretAppConfig, [MemorySource({"pin": 1234, "api_key": "top-secret"})])
    lazy.bind()

    with pytest.raises(ConfigValidationError) as exc_info, lazy.override({"debug": "not-a-bool"}):
        raise AssertionError("body must not execute on invalid override")

    error = exc_info.value
    assert error.field_path == "debug"
    assert error.sources == ("override",)
    assert error.original is None
    assert error.__cause__ is None
    assert "top-secret" not in str(error)
    assert "valid boolean" in str(error)


def test_lazy_config_defaults_sources_to_empty_for_bind_spec_and_bound_to() -> None:
    lazy = LazyConfig(AppConfig)
    spec = ResolutionSpec(AppConfig, [MemorySource(_BASE_DATA)])
    assert lazy.bound is False

    lazy.bind_spec(spec)
    assert lazy.value.database.host == "base-host"
    lazy.reset()
    assert lazy.bound is False

    with lazy.bound_to(spec):
        assert lazy.value.database.host == "base-host"
        assert lazy.value.name == "base-name"

    assert lazy.bound is False


def _parse_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _prefix_tag(raw: str) -> str:
    return f"v1:{raw}"


def _parse_secret_pin(raw: str) -> int:
    if raw.startswith("bad"):
        raise ValueError(f"rejected secret input {raw!r}")
    return int(raw)


def _parse_positive_int(raw: str) -> int:
    parsed = int(raw)
    if parsed <= 0:
        raise ValueError("must be positive")
    return parsed


_STR_MAP_ADAPTER: TypeAdapter[dict[str, str]] = TypeAdapter(dict[str, str])
_INT_KEY_MAP_ADAPTER: TypeAdapter[dict[int, str]] = TypeAdapter(dict[int, str])


class _ParsedNestedSection(BaseModel):
    allowed_queues: Annotated[list[str], ConfigField(parser=_parse_csv)] = ["default"]
    retries: Annotated[int, ConfigField(parser=_parse_positive_int)] = 1


class _ParsedWorkerConfig(BaseModel):
    worker: _ParsedNestedSection = _ParsedNestedSection()
    tag: Annotated[str, ConfigField(parser=_prefix_tag)] = "init"
    labels: Annotated[dict[str, str], ConfigField(parser=_STR_MAP_ADAPTER.validate_json)] = {}
    code_names: Annotated[dict[int, str], ConfigField(parser=_INT_KEY_MAP_ADAPTER.validate_json)] = {}
    pin: Annotated[Secret[int], ConfigField(parser=_parse_secret_pin)] = Secret(0)
    debug: bool = False


def test_override_applies_config_field_parsers_on_nested_paths_and_nested_scopes_without_double_parsing_base() -> None:
    lazy = LazyConfig(
        _ParsedWorkerConfig,
        [MemorySource({"worker": {"allowed_queues": "a, b"}, "tag": "alpha", "pin": "1234"})],
    )
    lazy.bind()

    assert lazy.value.worker.allowed_queues == ["a", "b"]
    assert lazy.value.tag == "v1:alpha"

    with lazy.override({"worker.allowed_queues": "q1, q2", "debug": True}):
        assert lazy.value.worker.allowed_queues == ["q1", "q2"]
        assert lazy.value.tag == "v1:alpha"
        assert lazy.value.debug is True
        with lazy.override({"tag": "beta"}):
            assert lazy.value.worker.allowed_queues == ["q1", "q2"]
            assert lazy.value.tag == "v1:beta"

    with lazy.override({"worker.allowed_queues": ["direct"]}):
        assert lazy.value.worker.allowed_queues == ["direct"]


def test_override_with_mapping_returning_parser_replaces_base_mapping_and_supports_non_str_keys() -> None:
    lazy = LazyConfig(
        _ParsedWorkerConfig,
        [MemorySource({"labels": '{"a": "1", "b": "2"}'})],
    )
    lazy.bind()
    assert lazy.value.labels == {"a": "1", "b": "2"}
    assert lazy.value.code_names == {}

    with lazy.override({"labels": '{"a": "new"}'}):
        assert lazy.value.labels == {"a": "new"}

    with lazy.override({"labels": "{}"}):
        assert lazy.value.labels == {}

    with lazy.override({"code_names": '{"2": "updated"}'}):
        assert lazy.value.code_names == {2: "updated"}


def test_override_non_secret_parser_failure_reports_override_source_and_original() -> None:
    lazy = LazyConfig(_ParsedWorkerConfig, [MemorySource({})])
    lazy.bind()

    with pytest.raises(ConfigValidationError) as exc_info, lazy.override({"worker.retries": "-5"}):
        raise AssertionError("body must not execute on invalid parser override")

    error = exc_info.value
    assert error.field_path == "worker.retries"
    assert error.sources == ("override",)
    assert isinstance(error.original, ValueError)
    assert "must be positive" in str(error)


def test_override_secret_parser_failure_reports_override_source_and_redacts_secrets() -> None:
    lazy = LazyConfig(_ParsedWorkerConfig, [MemorySource({"pin": "1234"})])
    lazy.bind()

    with pytest.raises(ConfigValidationError) as exc_info, lazy.override({"pin": "bad-secret-999"}):
        raise AssertionError("body must not execute on invalid secret parser override")

    error = exc_info.value
    assert error.field_path == "pin"
    assert error.sources == ("override",)
    assert error.original is None
    assert error.__cause__ is None
    assert "bad-secret-999" not in str(error)
    assert _REDACTED_ERROR_MESSAGE in str(error)
