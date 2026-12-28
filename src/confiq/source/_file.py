"""Local and remote file configuration source (ADR 0040, 0052)."""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from typing import Any

from confiq._imports import import_optional
from confiq._paths import validate_str_keyed_mapping
from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.loader._registry import loader_for_suffix


if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType

    from confiq.loader._loader import Loader


@dataclass(frozen=True)
class _RemoteBackend:
    """Optional module name and confiq extra backing a remote URI scheme."""

    module_name: str
    extra: str


_S3_BACKEND: _RemoteBackend = _RemoteBackend(module_name="s3fs", extra="s3")
_GCS_BACKEND: _RemoteBackend = _RemoteBackend(module_name="gcsfs", extra="gcs")
_ADL_BACKEND: _RemoteBackend = _RemoteBackend(module_name="adlfs", extra="adl")

_REMOTE_BACKENDS: dict[str, _RemoteBackend] = {
    "s3": _S3_BACKEND,
    "s3a": _S3_BACKEND,
    "gs": _GCS_BACKEND,
    "gcs": _GCS_BACKEND,
    "abfs": _ADL_BACKEND,
    "abfss": _ADL_BACKEND,
    "adl": _ADL_BACKEND,
    "az": _ADL_BACKEND,
}


class FileSource:
    """Read a local file or remote ``fsspec`` URI and decode it via a ``Loader``.

    Format is inferred from the path suffix (``.json`` built in; ``.toml`` via stdlib
    ``tomllib`` on Python 3.11+ or ``confiq[toml]``; ``.yaml``/``.yml`` via
    ``confiq[yaml]``). Remote URIs such as ``s3://``, ``gs://``, or ``abfs://`` require
    the matching extra (``confiq[s3]``, ``confiq[gcs]``, ``confiq[adl]``).
    """

    def __init__(
        self,
        path: str | Path,
        loader: Loader | None = None,
        *,
        required: bool = True,
        profile: str | None = None,
        storage_options: Mapping[str, Any] | None = None,
    ) -> None:
        """Create a local or remote file source.

        Args:
            path: Local filesystem path or remote URI (e.g. ``"config.toml"`` or
                ``"s3://bucket/app.yaml"``). Raises ValueError if empty.
            loader: Optional explicit Loader overriding suffix-based format detection.
            required: If True (default), raise SourceNotFoundError when the file is
                absent. Pass ``required=False`` for optional override files so absence
                contributes ``{}``.
            profile: Optional profile tag restricting participation to that profile.
            storage_options: Optional backend options forwarded to ``fsspec`` for remote
                URIs. Raises ValueError if supplied for a local path.
        """
        location: str = str(path)
        if not location.strip():
            raise ValueError("FileSource path must not be empty")
        self._location: str = location
        self._loader: Loader | None = loader
        self._required: bool = required
        self.profile: str | None = profile
        self._storage_options: Mapping[str, object] | None = (
            dict(storage_options) if storage_options is not None else None
        )
        if self._is_remote(self._location):
            self._local_path: Path | None = None
            self._suffix: str = self._remote_suffix(self._location)
        else:
            if storage_options is not None:
                raise ValueError(
                    "storage_options applies only to remote URIs (fsspec backends); "
                    + f"{self._location!r} is a local path.",
                )
            self._local_path = Path(path)
            self._suffix = self._local_path.suffix

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"file:{self._location}"

    def fetch(self) -> Mapping[str, Any]:
        """Read and decode the file, wrapping I/O and parse failures in SourceError.

        Raises SourceNotFoundError when a required file is absent, and lets missing optional
        extra ImportErrors propagate unwrapped.
        """
        content: bytes | None = (
            self._read_remote(self._location) if self._local_path is None else self._read_local(self._local_path)
        )
        if content is None:
            return {}
        return self._decode(content)

    def _decode(self, content: bytes) -> Mapping[str, Any]:
        """Select a loader and parse *content*, wrapping decoder errors in SourceError."""
        loader: Loader | None = self._loader if self._loader is not None else loader_for_suffix(self._suffix)
        if loader is None:
            raise SourceError(self.name, f"no loader for suffix {self._suffix!r}")
        try:
            parsed: object = loader.parse(content)
            return validate_str_keyed_mapping(parsed)
        except ImportError:
            raise
        except Exception as error:
            raise SourceError(self.name, str(error)) from error

    @staticmethod
    def _is_remote(path: str | Path) -> bool:
        """Report whether *path* carries a multi-character URI scheme (single-letter drives are local)."""
        scheme: str = urllib.parse.urlsplit(str(path)).scheme
        return len(scheme) > 1

    @staticmethod
    def _remote_suffix(uri: str) -> str:
        """Extract the file suffix from a remote URI path without query strings or Windows mangling."""
        uri_path: str = urllib.parse.urlsplit(uri).path
        return PurePosixPath(uri_path).suffix

    def _read_local(self, path: Path) -> bytes | None:
        """Read raw bytes from a local filesystem path, returning None for an absent optional file."""
        try:
            return path.read_bytes()
        except FileNotFoundError as error:
            if self._required:
                raise SourceNotFoundError(self.name, f"file not found: {path}") from error
            return None
        except OSError as error:
            raise SourceError(self.name, str(error)) from error

    def _read_remote(self, uri: str) -> bytes | None:
        """Read raw bytes from a remote URI via fsspec, returning None for an absent optional object (ADR 0052)."""
        scheme: str = urllib.parse.urlsplit(uri).scheme
        backend: _RemoteBackend | None = _REMOTE_BACKENDS.get(scheme)
        if backend is not None:
            _ = import_optional(backend.module_name, extra=backend.extra)
        fsspec_module: ModuleType = import_optional("fsspec", extra="remote")
        options: Mapping[str, object] = self._storage_options or {}
        try:
            with fsspec_module.open(uri, "rb", **options) as handle:  # pyright: ignore[reportAny]  # optional-dep module attr is Any
                return handle.read()  # pyright: ignore[reportAny]  # optional-dep handle is Any
        except FileNotFoundError as error:
            if self._required:
                raise SourceNotFoundError(self.name, f"remote object not found: {uri}") from error
            return None
        except Exception as error:
            raise SourceError(self.name, str(error)) from error
