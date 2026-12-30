"""confiq — typed configuration from an ordered list of sources."""

from __future__ import annotations

from confiq._cli import ConfigBind
from confiq._explain import Explanation
from confiq._explain import FieldOrigin
from confiq._field import ConfigField
from confiq._handle import ConfigHandle
from confiq._lazy import LazyConfig
from confiq._lazy import OverrideScope
from confiq._load import ResolutionSpec
from confiq._load import explain
from confiq._load import explain_async
from confiq._load import load
from confiq._load import load_async
from confiq._schemaless import SchemalessConfig
from confiq.exceptions import AmbiguousBindingError
from confiq.exceptions import AsyncRequiredError
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ConfiqError
from confiq.exceptions import ErrorContext
from confiq.exceptions import IntermediateBindTargetError
from confiq.exceptions import MissingConfigError
from confiq.exceptions import SchemaError
from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.exceptions import UnboundConfigError
from confiq.exceptions import UnknownBindTargetError
from confiq.source._argparse import ArgparseSource
from confiq.source._aws import AwsSecretsManagerSource
from confiq.source._click import ClickSource
from confiq.source._dotenv import DotenvSource
from confiq.source._env import EnvSource
from confiq.source._file import FileSource
from confiq.source._memory import MemorySource
from confiq.source._memory import MutableMemorySource
from confiq.source._secret_dir import SecretDirSource
from confiq.source._source import AsyncSource
from confiq.source._source import Source
from confiq.source._source import SyncCapableSource
from confiq.source._source import SyncSource
from confiq.source._typer import TyperSource


__all__: list[str] = [
    "AmbiguousBindingError",
    "ArgparseSource",
    "AsyncRequiredError",
    "AsyncSource",
    "AwsSecretsManagerSource",
    "ClickSource",
    "ConfigBind",
    "ConfigField",
    "ConfigHandle",
    "ConfigValidationError",
    "ConfiqError",
    "DotenvSource",
    "EnvSource",
    "ErrorContext",
    "Explanation",
    "FieldOrigin",
    "FileSource",
    "IntermediateBindTargetError",
    "LazyConfig",
    "MemorySource",
    "MissingConfigError",
    "MutableMemorySource",
    "OverrideScope",
    "ResolutionSpec",
    "SchemaError",
    "SchemalessConfig",
    "SecretDirSource",
    "Source",
    "SourceError",
    "SourceNotFoundError",
    "SyncCapableSource",
    "SyncSource",
    "TyperSource",
    "UnboundConfigError",
    "UnknownBindTargetError",
    "explain",
    "explain_async",
    "load",
    "load_async",
]
