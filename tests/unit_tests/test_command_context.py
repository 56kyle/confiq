"""Unit tests pinning the shared command-context snapshot helpers (`confiq.source._command_context`)."""

from __future__ import annotations

from typing import Annotated

import pytest

from confiq._cli import ConfigBind
from confiq.source._command_context import _callback_binds
from confiq.source._command_context import _config_bind_in
from confiq.source._command_context import capture_bindings
from confiq.source._source import RawBinding
from tests.helpers import FakeCommandContext
from tests.helpers import FakeParam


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
