"""Unit tests pinning the resolution explanation projection (`confiq._explain`, ADR 0056)."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Secret
from pydantic import SecretStr

from confiq._explain import SECRET_MASK
from confiq._explain import Explanation
from confiq._explain import FieldOrigin
from confiq._explain import ResolutionOutcome
from confiq._explain import _collapse_subtree_origin
from confiq._explain import _format_entry
from confiq._explain import _mask_if_secret
from confiq._explain import _read_resolved_path
from confiq._explain import build_explanation
from confiq._merge import ResolvedSnapshot
from confiq._paths import LookupHit
from confiq._schemaless import SchemalessConfig
from confiq.adapter._path_table import build_path_table
from confiq.adapter._path_table import secret_paths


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
    optional_secret: SecretStr | None = None


@pytest.mark.parametrize(
    ("value", "is_secret", "expected"),
    [
        pytest.param("plain", False, "plain", id="non-secret"),
        pytest.param(SecretStr("hunter2"), True, SECRET_MASK, id="non-none-secret"),
        pytest.param(None, True, None, id="none-secret"),
    ],
)
def test__mask_if_secret_with_axis(value: object, is_secret: bool, expected: object) -> None:
    assert _mask_if_secret(value, is_secret=is_secret) == expected


@pytest.mark.parametrize(
    ("root", "parts", "expected"),
    [
        pytest.param(_Settings(db=_Db(host="prod")), ["db", "host"], LookupHit("prod"), id="model-field"),
        pytest.param(_Settings(db=_Db(host="prod")), ["db", "missing"], None, id="model-missing"),
        pytest.param(_Settings(db=_Db(host="prod")), ["model_dump"], None, id="model-method-ignored"),
        pytest.param({"a": {"b": 1}}, ["a", "b"], LookupHit(1), id="mapping-key"),
        pytest.param({"a": {"b": 1}}, ["a", "c"], None, id="mapping-missing"),
    ],
)
def test__read_resolved_path_with_axis(root: object, parts: list[str], expected: LookupHit | None) -> None:
    assert _read_resolved_path(root, parts) == expected


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        pytest.param(
            FieldOrigin(path="db.port", value=5432, source=None),
            "db.port = 5432  (<default>)",
            id="default",
        ),
        pytest.param(
            FieldOrigin(path="db.host", value="prod", source="env:APP"),
            "db.host = 'prod'  (from env:APP)",
            id="single-source",
        ),
        pytest.param(
            FieldOrigin(
                path="db.host",
                value="prod",
                source="cli:click",
                shadowed=("file:base.toml", "env:APP"),
            ),
            "db.host = 'prod'  (from cli:click, overriding file:base.toml, env:APP)",
            id="shadowed-trail",
        ),
    ],
)
def test__format_entry_with_axis(entry: FieldOrigin, expected: str) -> None:
    assert _format_entry(entry) == expected


def test_build_explanation_for_typed_schema_sorts_masks_secrets_and_marks_defaults() -> None:
    value = _Settings(db=_Db(host="prod", port=5432, password=SecretStr("topsecret")))
    snapshot = ResolvedSnapshot(
        merged={"db": {"host": "prod", "password": "topsecret"}},
        provenance={"db.host": "env:APP", "db.password": "aws-secrets:db"},
        shadowed={"db.host": ("file:base.toml",)},
    )

    explanation = build_explanation(
        ResolutionOutcome(
            schema=_Settings,
            value=value,
            metadata=build_path_table(_Settings),
            snapshot=snapshot,
            secrets=secret_paths(_Settings),
        ),
    )

    assert explanation.value is value
    by_path = {entry.path: entry for entry in explanation.entries}
    assert list(by_path) == ["db.host", "db.password", "db.port", "optional_secret"]
    assert by_path["db.host"] == FieldOrigin(
        path="db.host",
        value="prod",
        source="env:APP",
        shadowed=("file:base.toml",),
        is_secret=False,
    )
    assert by_path["db.password"] == FieldOrigin(
        path="db.password",
        value=SECRET_MASK,
        source="aws-secrets:db",
        shadowed=(),
        is_secret=True,
    )
    assert by_path["db.port"] == FieldOrigin(
        path="db.port",
        value=5432,
        source=None,
        shadowed=(),
        is_secret=False,
    )
    assert by_path["optional_secret"] == FieldOrigin(
        path="optional_secret",
        value=None,
        source=None,
        shadowed=(),
        is_secret=True,
    )
    rendered = str(explanation)
    assert "topsecret" not in rendered
    assert SECRET_MASK in rendered


def test_build_explanation_for_schemaless_projects_snapshot_leaves() -> None:
    merged = {"db": {"host": "prod"}, "debug": True}
    snapshot = ResolvedSnapshot(
        merged=merged,
        provenance={"db.host": "env:APP", "debug": "file:base.toml"},
        shadowed={"db.host": ("file:base.toml",)},
    )
    value = SchemalessConfig(merged)

    explanation = build_explanation(
        ResolutionOutcome(
            schema=SchemalessConfig,
            value=value,
            metadata={},
            snapshot=snapshot,
            secrets=frozenset(),
        ),
    )

    assert explanation == Explanation(
        value=value,
        entries=(
            FieldOrigin(path="db.host", value="prod", source="env:APP", shadowed=("file:base.toml",), is_secret=False),
            FieldOrigin(path="debug", value=True, source="file:base.toml", shadowed=(), is_secret=False),
        ),
    )


@dataclass
class _DataclassWithUnsetField:
    host: str
    computed: int = field(init=False)


def test__read_resolved_path_with_unset_init_false_dataclass_field_returns_none() -> None:
    instance = _DataclassWithUnsetField(host="localhost")

    assert _read_resolved_path(instance, ["host"]) == LookupHit("localhost")
    assert _read_resolved_path(instance, ["computed"]) is None


def test__collapse_subtree_origin_ignores_flat_dotted_key_unrelated_to_secret_mapping() -> None:
    snapshot = ResolvedSnapshot(
        merged={"creds.other": "public"},
        provenance={"creds.other": "file:public.toml"},
        segments={"creds.other": ("creds.other",)},
    )

    assert _collapse_subtree_origin("creds", snapshot).source is None


class _SecretBagSchema(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    creds: Secret[dict[str, str]] = Secret({})


def test_build_explanation_collapses_secret_mapping_with_dotted_child_key() -> None:
    snapshot = ResolvedSnapshot(
        merged={"creds": {"api.key": "secret-val"}},
        provenance={"creds.api.key": "vault"},
        segments={"creds.api.key": ("creds", "api.key")},
    )
    explanation = build_explanation(
        ResolutionOutcome(
            schema=_SecretBagSchema,
            value=_SecretBagSchema(creds=Secret({"api.key": "secret-val"})),
            metadata=build_path_table(_SecretBagSchema),
            snapshot=snapshot,
            secrets=secret_paths(_SecretBagSchema),
        ),
    )

    assert explanation.entries == (
        FieldOrigin(path="creds", value=SECRET_MASK, source="vault", shadowed=(), is_secret=True),
    )


def test_explanation_getitem_returns_entry_by_exact_path_including_dotted_keys() -> None:
    host_origin = FieldOrigin(path="db.host", value="prod", source="env:APP")
    label_origin = FieldOrigin(path="labels.app.kubernetes.io/env", value="staging", source="file:base.toml")
    explanation = Explanation(value=_Settings(), entries=(host_origin, label_origin))

    assert explanation["db.host"] == host_origin
    assert explanation["labels.app.kubernetes.io/env"] == label_origin
    with pytest.raises(KeyError, match=r"db\.missing"):
        _ = explanation["db.missing"]


def test_explanation_contains_checks_exact_paths_and_handles_non_str_safely() -> None:
    host_origin = FieldOrigin(path="db.host", value="prod", source="env:APP")
    label_origin = FieldOrigin(path="labels.app.kubernetes.io/env", value="staging", source="file:base.toml")
    explanation = Explanation(value=_Settings(), entries=(host_origin, label_origin))

    assert "db.host" in explanation
    assert "labels.app.kubernetes.io/env" in explanation
    assert "db.missing" not in explanation
    assert 123 not in explanation
    assert [] not in explanation


def test_explanation_get_returns_entry_or_default() -> None:
    host_origin = FieldOrigin(path="db.host", value="prod", source="env:APP")
    explanation = Explanation(value=_Settings(), entries=(host_origin,))
    sentinel = object()

    assert explanation.get("db.host") == host_origin
    assert explanation.get("db.missing") is None
    assert explanation.get("db.missing", sentinel) is sentinel


def test_explanation_replace_rebuilds_keyed_index() -> None:
    first = FieldOrigin(path="db.host", value="prod", source="env:APP")
    second = FieldOrigin(path="db.port", value=6432, source="env:APP")
    original = Explanation(value=_Settings(), entries=(first,))

    updated = replace(original, entries=(second,))

    assert "db.host" not in updated
    assert updated["db.port"] == second


def test_explanation_preserves_equality_and_hashability_with_keyed_index() -> None:
    entry = FieldOrigin(path="db.host", value="prod", source="env:APP")
    first = Explanation(value=_Settings(), entries=(entry,))
    second = Explanation(value=_Settings(), entries=(entry,))

    assert first == second
    assert hash(first) == hash(second)


def test_explanation_rejects_duplicate_entry_paths() -> None:
    first = FieldOrigin(path="db.host", value="a", source="low")
    second = FieldOrigin(path="db.host", value="b", source="high")

    with pytest.raises(ValueError, match=r"duplicate explanation entry path: 'db\.host'"):
        _ = Explanation(value=_Settings(), entries=(first, second))
