"""Unit tests pinning the shared command-context snapshot helpers (`confiq.source._command_context`)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Annotated

import click
import pytest

from confiq._cli import ConfigBind
from confiq.exceptions import SchemaError
from confiq.source._command_context import _callback_binds
from confiq.source._command_context import _config_bind_in
from confiq.source._command_context import _context_chain
from confiq.source._command_context import capture_bindings
from confiq.source._command_context import validate_command_context
from confiq.source._source import RawBinding
from tests.helpers import FakeCommandContext
from tests.helpers import FakeParam


if TYPE_CHECKING:

    class _TypeCheckingOnlyContext:
        pass


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        pytest.param(Annotated[str, ConfigBind("db.host")], ConfigBind("db.host"), id="explicit-bind"),
        pytest.param(Annotated[str, ConfigBind(None)], ConfigBind(None), id="explicit-opt-out"),
        pytest.param(Annotated[str, "unrelated"], None, id="annotated-without-bind"),
        pytest.param(str, None, id="plain-type"),
    ],
)
def test__config_bind_in_with_axis(hint: object, expected: ConfigBind | None) -> None:
    assert _config_bind_in(hint) == expected


def test__callback_binds_extracts_annotated_markers() -> None:
    def _cb(
        db_host: Annotated[str, ConfigBind("database.host")],
        verbose: Annotated[bool, ConfigBind(None)],
        plain: int,
    ) -> None:
        del db_host, verbose, plain

    assert _callback_binds(_cb) == {
        "db_host": ConfigBind("database.host"),
        "verbose": ConfigBind(None),
    }


def test__callback_binds_with_none_or_unresolvable_annotations_returns_empty() -> None:
    def _dangling(x: "MissingType") -> None:  # pyright: ignore[reportUndefinedVariable]  # noqa: F821  # testing graceful degradation
        del x

    assert _callback_binds(None) == {}
    assert _callback_binds(_dangling) == {}


def test_capture_bindings_skips_defaults_and_unnamed_params_and_attaches_markers() -> None:
    def _cb(db_port: Annotated[str, ConfigBind("database.port")], host: str) -> None:
        del db_port, host

    ctx = FakeCommandContext(
        params={"db_port": "8080", "host": "cli-host", "defaulted": "d", "unset": None},
        sources={"db_port": "COMMANDLINE", "host": "ENVIRONMENT", "defaulted": "DEFAULT", "unset": None},
        callback=_cb,
        extra_params=[FakeParam(None)],
    )

    assert capture_bindings(ctx) == (
        RawBinding("db_port", "8080", ConfigBind("database.port")),
        RawBinding("host", "cli-host", None),
    )


def test__config_bind_in_with_duplicate_markers_raises_schema_error() -> None:
    duplicate = Annotated[str, ConfigBind("db.host"), ConfigBind("db.port")]

    with pytest.raises(SchemaError, match="multiple ConfigBind"):
        _ = _config_bind_in(duplicate, parameter_name="db_host")


def test__callback_binds_with_duplicate_markers_raises_schema_error() -> None:
    def _cb(host: Annotated[str, ConfigBind("a"), ConfigBind("b")]) -> None:
        del host

    with pytest.raises(SchemaError, match="host"):
        _ = _callback_binds(_cb)


@pytest.mark.parametrize(
    "invalid_context",
    [
        pytest.param(None, id="none"),
        pytest.param("not-a-context", id="string"),
        pytest.param(object(), id="plain-object"),
    ],
)
def test_validate_command_context_rejects_incompatible_objects(invalid_context: object) -> None:
    with pytest.raises(RuntimeError, match="CommandContext"):
        _ = validate_command_context(invalid_context, framework="Click")


def test__callback_binds_preserves_valid_config_bind_when_sibling_annotation_is_unresolvable() -> None:
    def _callback(
        ctx: _TypeCheckingOnlyContext,
        port: Annotated[int | None, ConfigBind("database.port")] = None,
    ) -> _TypeCheckingOnlyContext | None:
        _ = (ctx, port)
        return None

    assert _callback_binds(_callback) == {"port": ConfigBind("database.port")}


def test__callback_binds_unwraps_click_pass_context_with_unresolvable_sibling() -> None:
    @click.pass_context
    def _callback(
        ctx: _TypeCheckingOnlyContext,
        port: Annotated[int | None, ConfigBind("database.port")] = None,
    ) -> None:
        _ = (ctx, port)

    assert _callback_binds(_callback) == {"port": ConfigBind("database.port")}


def test__context_chain_terminates_on_cyclic_parent_reference() -> None:
    root = FakeCommandContext(params={"host": "root"})
    child = FakeCommandContext(params={"port": "8080"})
    root.parent = child  # pyright: ignore[reportAttributeAccessIssue]  # synthetic cycle guard test
    child.parent = root  # pyright: ignore[reportAttributeAccessIssue]  # synthetic cycle guard test

    assert _context_chain(child) == [root, child]
