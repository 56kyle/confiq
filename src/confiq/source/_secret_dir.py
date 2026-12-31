"""Directory-of-files secret source for Docker and Kubernetes secret mounts (ADR 0065)."""

from __future__ import annotations

import codecs
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import validate_and_copy_aliases
from confiq.source._env_mapping import validate_delimiter
from confiq.source._env_mapping import validate_optional_prefix
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


_NO_SELECTOR_MESSAGE: str = "SecretDirSource requires a prefix or at least one alias when prefix is None."


class SecretDirSource:
    """Read file-mounted secrets from a directory such as ``/run/secrets``.

    Each regular file (or symlink resolving to a regular file, matching Kubernetes Secret
    volume mounts) maps its filename to a nested config path by splitting on ``delimiter``
    and lowercasing segments (for example, ``DATABASE__PASSWORD`` or ``database__password``
    maps to ``database.password``). Subdirectories are always skipped; dot-prefixed entries
    (such as Kubernetes ``..data`` and ``..2026_*`` rotation directories or ``.DS_Store``)
    are skipped unless a filename is explicitly mapped via ``aliases``.
    """

    def __init__(
        self,
        path: str | Path = "/run/secrets",
        *,
        prefix: str | None = "",
        delimiter: str = "__",
        aliases: Mapping[str, str] | None = None,
        required: bool = False,
        strip_newlines: bool = True,
        encoding: str = "utf-8",
        profile: str | None = None,
    ) -> None:
        r"""Create a directory-of-files secret source.

        Args:
            path: Directory containing secret files (defaults to ``"/run/secrets"``).
                Raises TypeError if not str or Path, and ValueError if empty.
            prefix: Optional filename prefix matched before *delimiter*. Defaults to ``""``
                to read all non-hidden files in *path*. Pass a non-empty string (e.g.
                ``"APP"``) to read only prefixed filenames, or None with *aliases* to read
                only explicitly named files. Emits a UserWarning if a non-empty *prefix*
                ends with delimiter characters.
            delimiter: Non-empty nesting separator for filenames (defaults to ``"__"``).
                Raises ValueError if empty.
            aliases: Optional mapping from dotted config leaf paths to single filenames in
                *path*, e.g. ``{"database.password": "db-password"}``. Aliased files are
                excluded from the convention scan and win over prefix-matched files at the
                same path. Raises ValueError if any alias filename contains a path
                separator, NUL byte, or names ``"."`` / ``".."``.
            required: If True, raise SourceNotFoundError when *path* does not exist;
                defaults to False (absent directory contributes ``{}``).
            strip_newlines: If True (default), strip trailing ``\r`` and ``\n`` characters
                from each file value while preserving spaces and internal newlines.
            encoding: Text encoding used to decode secret files (defaults to ``"utf-8"``).
                Raises TypeError if not str, ValueError if empty, or LookupError if
                unknown or not a bytes-to-text codec.
            profile: Optional profile tag restricting participation to that profile.
        """
        validated_path: Path = _validate_directory_path(path)
        validate_optional_prefix(prefix)
        validate_delimiter(delimiter)
        _validate_encoding(encoding)
        copied_aliases: dict[str, str] = validate_and_copy_aliases(aliases)
        _validate_alias_filenames(copied_aliases)
        if prefix is None and not copied_aliases:
            raise ValueError(_NO_SELECTOR_MESSAGE)
        warn_trailing_prefix_delimiter(prefix, delimiter)
        self._path: Path = validated_path
        self._prefix: str | None = prefix
        self._delimiter: str = delimiter
        self._aliases: dict[str, str] = copied_aliases
        self._aliased_names: frozenset[str] = frozenset(copied_aliases.values())
        self._required: bool = required
        self._strip_newlines: bool = strip_newlines
        self._encoding: str = encoding
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"secret-dir:{self._path}"

    @property
    def aliases(self) -> Mapping[str, str]:
        """Return a copy of the declared ``{dotted_config_path: filename}`` alias map."""
        return dict(self._aliases)

    @property
    def alias_targets(self) -> Sequence[str]:
        """Return declared dotted config paths targeted by aliases."""
        return tuple(self._aliases)

    def fetch(self) -> Mapping[str, Any]:
        """Read matching secret files from the directory and nest them into config paths (ADR 0065).

        Raises SourceNotFoundError when *required* is True and the directory is absent,
        and SourceError when the path is not a directory or a matching file cannot be
        read or decoded. Raw secret contents are never included in decode error messages.
        """
        entries: list[Path] | None = self._list_entries()
        if entries is None:
            return {}
        raw_values: dict[str, str] = self._read_matching_entries(entries)
        return flat_to_nested(
            raw_values,
            prefix=self._prefix,
            delimiter=self._delimiter,
            aliases=self._aliases,
        )

    def _list_entries(self) -> list[Path] | None:
        """Return sorted child paths of the secret directory, or None if optional and absent."""
        try:
            return sorted(self._path.iterdir(), key=lambda entry: entry.name)
        except FileNotFoundError as error:
            if self._required:
                raise SourceNotFoundError(self.name, "directory not found") from error
            return None
        except NotADirectoryError as error:
            raise SourceError(self.name, "path is not a directory") from error
        except OSError as error:
            raise SourceError(self.name, str(error)) from error

    def _read_matching_entries(self, entries: Sequence[Path]) -> dict[str, str]:
        """Read all regular files (following symlinks) selected by prefix or aliases."""
        values: dict[str, str] = {}
        for entry in entries:
            filename: str = entry.name
            if not self._should_read_filename(filename):
                continue
            content: str | None = self._read_entry_text(entry)
            if content is not None:
                values[filename] = content
        return values

    def _should_read_filename(self, filename: str) -> bool:
        """Report whether *filename* is selected by explicit aliases or the active prefix."""
        if filename in self._aliased_names:
            return True
        if filename.startswith("."):
            return False
        if self._prefix is None:
            return False
        if not self._prefix:
            return True
        boundary: str = f"{self._prefix}{self._delimiter}"
        return filename.startswith(boundary) and len(filename) > len(boundary)

    def _read_entry_text(self, entry: Path) -> str | None:
        """Read one matching file entry, returning None for non-file entries like subdirectories."""
        try:
            if entry.is_symlink() and not entry.exists():
                raise SourceError(self.name, f"broken symlink {entry.name!r}")
            if not entry.is_file():
                return None
            raw_bytes: bytes = entry.read_bytes()
            text: str = raw_bytes.decode(self._encoding)
        except SourceError:
            raise
        except UnicodeDecodeError as error:
            raise SourceError(
                self.name,
                f"failed to decode {entry.name!r} as {self._encoding}: {error.reason}",
            ) from None
        except OSError as error:
            raise SourceError(self.name, f"failed to read {entry.name!r}: {error}") from error
        return text.rstrip("\r\n") if self._strip_newlines else text


def _validate_directory_path(path: object) -> Path:
    """Verify *path* is a non-empty str or Path and return it as a Path."""
    if not isinstance(path, (str, Path)):
        raise TypeError(f"SecretDirSource path must be str or Path, got {type(path).__name__}")
    if not str(path).strip():
        raise ValueError("SecretDirSource path must not be empty")
    return Path(path)


def _validate_encoding(encoding: object) -> None:
    """Refuse a non-str, empty, unknown, or non-text encoding."""
    if not isinstance(encoding, str):
        raise TypeError(f"encoding must be str, got {type(encoding).__name__}")
    if not encoding.strip():
        raise ValueError("encoding must be a non-empty string")
    _ = codecs.lookup(encoding)
    with suppress(UnicodeDecodeError):
        _ = b"\x00".decode(encoding)


def _validate_alias_filenames(aliases: Mapping[str, str]) -> None:
    """Refuse alias values containing path separators, NUL bytes, or relative directory markers."""
    for target_path, filename in aliases.items():
        if "/" in filename or "\\" in filename or "\x00" in filename or filename in {".", ".."}:
            raise ValueError(
                f"SecretDirSource alias for {target_path!r} must be a single filename, got {filename!r}",
            )
