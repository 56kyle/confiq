"""Integration tests pinning the Stage 7 CLI binding sources against REAL frameworks (ADR 0027, 0032).

These drive click / typer / argparse end to end: a real command is invoked, a real CLI source is
constructed inside it (grabbing the ambient context per ADR 0032), and load() resolves the binding
against a nested schema's path table. No mocks — the seam under test is the framework ↔ binding-source
↔ resolver chain, so the frameworks are driven for real via their own CliRunners.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
from typing import TYPE_CHECKING
from typing import Any

import click
import pytest
import typer
from click.testing import CliRunner
from pydantic import BaseModel
from typer.testing import CliRunner as TyperCliRunner
from typing_extensions import Annotated

import confiq
from confiq import ArgparseSource
from confiq import ClickSource
from confiq import ConfigBind
from confiq import MemorySource
from confiq import TyperSource
from confiq import load
from confiq.exceptions import ConfigValidationError
from confiq.source._command_context import NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE


if TYPE_CHECKING:
    from collections.abc import Mapping


class Database(BaseModel):
    host: str
    port: int


class Schema(BaseModel):
    database: Database


_BASE: Mapping[str, Any] = {"database": {"host": "base-host", "port": 1}}

# ADR 0054's provenance fix only bites where typer vendors its own Click fork (typer>=0.26): there the
# vendored context stack is present-but-empty inside a pure Click command, so a TyperSource() must raise
# rather than silently capturing the Click bindings under cli:typer. Under typer<0.26 there is no
# typer._click, so that same construction legitimately falls through to real Click and succeeds (the
# supported pre-vendoring path). The tests below split on which environment is running.
_TYPER_VENDORS_CLICK = importlib.util.find_spec("typer._click") is not None


def test_click_source_lets_explicitly_set_options_win_at_their_bound_paths() -> None:
    captured: dict[str, Schema] = {}

    @click.command()
    @click.option("--database-host")
    @click.option("--db-port")
    @click.option("--verbose", is_flag=True)
    def cmd(
        database_host: str,
        db_port: Annotated[str, ConfigBind("database.port")],
        verbose: bool,
    ) -> None:
        captured["cfg"] = load(Schema, [MemorySource(_BASE), ClickSource()])

    result = CliRunner().invoke(cmd, ["--database-host", "cli-host", "--db-port", "8080"])

    assert result.exit_code == 0, result.output
    assert captured["cfg"].database.host == "cli-host"
    assert captured["cfg"].database.port == 8080


def test_click_source_with_unset_option_does_not_contribute_leaving_base_intact() -> None:
    captured: dict[str, Schema] = {}

    @click.command()
    @click.option("--database-host")
    @click.option("--db-port")
    def cmd(database_host: str, db_port: Annotated[str, ConfigBind("database.port")]) -> None:
        captured["cfg"] = load(Schema, [MemorySource(_BASE), ClickSource()])

    result = CliRunner().invoke(cmd, ["--db-port", "8080"])

    assert result.exit_code == 0, result.output
    assert captured["cfg"].database.host == "base-host"
    assert captured["cfg"].database.port == 8080


def test_click_source_bad_cli_value_provenance_names_cli_click() -> None:
    @click.command()
    @click.option("--db-port")
    def cmd(db_port: Annotated[str, ConfigBind("database.port")]) -> None:
        load(Schema, [MemorySource(_BASE), ClickSource()])

    result = CliRunner().invoke(cmd, ["--db-port", "notanum"])

    assert isinstance(result.exception, ConfigValidationError)
    assert result.exception.field_path == "database.port"
    assert result.exception.sources == ("cli:click",)


def test_click_source_replays_a_frozen_snapshot_without_a_live_context() -> None:
    captured: dict[str, ClickSource] = {}

    @click.command()
    @click.option("--db-port")
    def cmd(db_port: Annotated[str, ConfigBind("database.port")]) -> None:
        captured["source"] = ClickSource()

    result = CliRunner().invoke(cmd, ["--db-port", "8080"])

    assert result.exit_code == 0, result.output
    source = captured["source"]
    assert list(source.raw_bindings()) == list(source.raw_bindings())


def test_click_source_constructed_outside_an_invocation_raises_runtime_error() -> None:
    expected = NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Click")
    with pytest.raises(RuntimeError, match=re.escape(expected)):
        ClickSource()


def test_typer_source_binds_via_convention_and_config_bind_through_typer_wrapping() -> None:
    captured: dict[str, Schema] = {}
    app = typer.Typer()

    @app.command()
    def main(
        database_host: Annotated[str, typer.Option()] = "unset",
        db_port: Annotated[str, typer.Option(), ConfigBind("database.port")] = "unset",
    ) -> None:
        captured["cfg"] = load(Schema, [MemorySource(_BASE), TyperSource()])

    result = TyperCliRunner().invoke(app, ["--database-host", "typer-host", "--db-port", "8080"])

    assert result.exit_code == 0, result.output
    assert captured["cfg"].database.host == "typer-host"
    assert captured["cfg"].database.port == 8080


@pytest.mark.skipif(not _TYPER_VENDORS_CLICK, reason="typer<0.26 does not vendor Click at typer._click")
def test_typer_source_inside_a_pure_click_command_raises_when_click_is_vendored() -> None:
    @click.command()
    @click.option("--db-port")
    def cmd(db_port: str) -> None:
        TyperSource()

    result = CliRunner().invoke(cmd, ["--db-port", "8080"])

    expected = NO_ACTIVE_CONTEXT_MESSAGE_TEMPLATE.format(framework="Typer")
    assert isinstance(result.exception, RuntimeError)
    assert str(result.exception) == expected


@pytest.mark.skipif(_TYPER_VENDORS_CLICK, reason="typer>=0.26 vendors Click, so the fallthrough is gone")
def test_typer_source_inside_a_pure_click_command_falls_through_to_click_when_not_vendored() -> None:
    captured: dict[str, TyperSource] = {}

    @click.command()
    @click.option("--db-port")
    def cmd(db_port: str) -> None:
        captured["source"] = TyperSource()

    result = CliRunner().invoke(cmd, ["--db-port", "8080"])

    assert result.exit_code == 0, result.output
    bindings = captured["source"].raw_bindings()
    assert [(binding.name, binding.value) for binding in bindings] == [("db_port", "8080")]


def test_argparse_source_with_suppress_defaults_only_contributes_set_args() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-host", dest="database_host", default=argparse.SUPPRESS)
    parser.add_argument("--db-port", dest="db_port", default=argparse.SUPPRESS)
    namespace = parser.parse_args(["--db-port", "8080"])

    result = load(
        Schema,
        [MemorySource(_BASE), ArgparseSource(namespace, bind_map={"db_port": "database.port"})],
    )

    assert isinstance(result, Schema)
    assert result.database.host == "base-host"
    assert result.database.port == 8080


def test_argparse_source_with_parser_skips_values_equal_to_default() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-host", dest="database_host", default="base-host")
    unset = parser.parse_args([])
    set_arg = parser.parse_args(["--database-host", "cli-host"])

    unset_bindings = ArgparseSource(unset, parser=parser).raw_bindings()
    set_bindings = ArgparseSource(set_arg, parser=parser).raw_bindings()

    assert unset_bindings == ()
    assert [binding.name for binding in set_bindings] == ["database_host"]


def test_argparse_source_binds_unmapped_arg_via_convention() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-host", dest="database_host", default=argparse.SUPPRESS)
    namespace = parser.parse_args(["--database-host", "cli-host"])

    result = load(Schema, [MemorySource(_BASE), ArgparseSource(namespace)])

    assert isinstance(result, Schema)
    assert result.database.host == "cli-host"
    assert result.database.port == 1


def test_options_from_is_retired_from_public_api() -> None:
    assert not hasattr(confiq, "options_from")
    assert "options_from" not in confiq.__all__


def test_typer_source_captures_parent_callback_and_subcommand_flags_with_leaf_winning() -> None:
    captured: dict[str, Schema] = {}
    app = typer.Typer()

    @app.callback()
    def root(
        database_host: Annotated[str | None, typer.Option()] = None,
        db_port: Annotated[str | None, typer.Option(), ConfigBind("database.port")] = None,
    ) -> None:
        _ = (database_host, db_port)

    @app.command()
    def deploy(
        db_port: Annotated[str | None, typer.Option(), ConfigBind("database.port")] = None,
    ) -> None:
        _ = db_port
        captured["cfg"] = load(Schema, [MemorySource(_BASE), TyperSource()])

    result = TyperCliRunner().invoke(
        app,
        ["--database-host", "parent-host", "--db-port", "5000", "deploy", "--db-port", "9000"],
    )

    assert result.exit_code == 0, result.output
    assert captured["cfg"].database.host == "parent-host"
    assert captured["cfg"].database.port == 9000


def test_click_source_captures_parent_group_and_subcommand_flags() -> None:
    captured: dict[str, Schema] = {}

    @click.group()
    @click.option("--database-host")
    def group(database_host: str | None) -> None:
        _ = database_host

    @group.command()
    @click.option("--db-port")
    def deploy(db_port: Annotated[str | None, ConfigBind("database.port")]) -> None:
        _ = db_port
        captured["cfg"] = load(Schema, [MemorySource(_BASE), ClickSource()])

    result = CliRunner().invoke(group, ["--database-host", "group-host", "deploy", "--db-port", "7000"])

    assert result.exit_code == 0, result.output
    assert captured["cfg"].database.host == "group-host"
    assert captured["cfg"].database.port == 7000
