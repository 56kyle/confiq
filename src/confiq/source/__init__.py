"""Built-in configuration sources and source protocols."""

from __future__ import annotations

from confiq.source._argparse import ArgparseSource
from confiq.source._aws import AwsSecretsManagerSource
from confiq.source._click import ClickSource
from confiq.source._command_context import CommandContext
from confiq.source._dotenv import DotenvSource
from confiq.source._env import EnvSource
from confiq.source._file import FileSource
from confiq.source._memory import MemorySource
from confiq.source._memory import MutableMemorySource
from confiq.source._secret_dir import SecretDirSource
from confiq.source._source import AliasedSource
from confiq.source._source import AsyncSource
from confiq.source._source import BindingSource
from confiq.source._source import RawBinding
from confiq.source._source import Source
from confiq.source._source import SyncCapableSource
from confiq.source._source import SyncSource
from confiq.source._typer import TyperSource


__all__: list[str] = [
    "AliasedSource",
    "ArgparseSource",
    "AsyncSource",
    "AwsSecretsManagerSource",
    "BindingSource",
    "ClickSource",
    "CommandContext",
    "DotenvSource",
    "EnvSource",
    "FileSource",
    "MemorySource",
    "MutableMemorySource",
    "RawBinding",
    "SecretDirSource",
    "Source",
    "SyncCapableSource",
    "SyncSource",
    "TyperSource",
]
