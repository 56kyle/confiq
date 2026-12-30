"""Dotenv (.env) file configuration source (confiq[dotenv])."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from confiq._imports import import_optional
from confiq._paths import is_object_mapping
from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import parse_aliases
from confiq.source._env_mapping import validate_delimiter
from confiq.source._env_mapping import validate_optional_prefix
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence
    from types import ModuleType


_NO_SELECTOR_MESSAGE: str = (
    "DotenvSource requires a prefix or at least one alias when prefix is None."
)


class DotenvSource:
    """Read a ``.env`` file via ``python-dotenv`` (``confiq[dotenv]``) and nest keys by delimiter.

    By default, ``prefix=""`` and ``delimiter="__"`` map unprefixed entries such as
    ``DATABASE__HOST=localhost`` to ``database.host``. Pass ``prefix="APP"`` to read a
    prefixed ``.env`` file (``APP__DATABASE__HOST=localhost``), or pass ``prefix=None``
    with explicit ``aliases`` (``{"database.url": "DATABASE_URL"}``) to read only declared
    keys from a shared ``.env`` file.
    """

    def __init__(
        self,
        path: str | Path = ".env",
        *,
        prefix: str | None = "",
        delimiter: str = "__",
        aliases: Mapping[str, str] | None = None,
        required: bool = False,
        profile: str | None = None,
    ) -> None:
        """Create a ``.env`` file source.

        Args:
            path: Path to the ``.env`` file (defaults to ``".env"``). Raises ValueError if
                empty or whitespace-only.
            prefix: Optional namespace prefix matched before *delimiter* (defaults to ``""``
                for unprefixed ``.env`` files). Pass None with *aliases* to read only
                explicitly named variables from a shared ``.env`` file; raises ValueError
                if None without *aliases*. Emits a UserWarning if a non-empty *prefix* ends
                with delimiter characters such as ``"APP_"``.
            delimiter: Non-empty nesting separator (defaults to ``"__"``). Raises ValueError
                if empty.
            aliases: Optional mapping from dotted config leaf paths to ``.env`` variable
                names, e.g. ``{"database.url": "DATABASE_URL"}``. Aliased variables are
                excluded from the convention scan and win over prefix-matched variables
                at the same path.
            required: If True, raise SourceNotFoundError when *path* is absent; defaults to
                False (absent ``.env`` contributes ``{}``).
            profile: Optional profile tag restricting participation to that profile.
        """
        if not str(path).strip():
            raise ValueError("DotenvSource path must not be empty")
        validate_optional_prefix(prefix)
        validate_delimiter(delimiter)
        copied_aliases: dict[str, str] = parse_aliases(aliases)
        if prefix is None and not copied_aliases:
            raise ValueError(_NO_SELECTOR_MESSAGE)
        warn_trailing_prefix_delimiter(prefix, delimiter)
        self._path: Path = Path(path)
        self._prefix: str | None = prefix
        self._delimiter: str = delimiter
        self._aliases: dict[str, str] = copied_aliases
        self._required: bool = required
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"dotenv:{self._path}"

    @property
    def aliases(self) -> Mapping[str, str]:
        """Return a copy of the declared ``{dotted_config_path: dotenv_key}`` alias map."""
        return dict(self._aliases)

    @property
    def alias_targets(self) -> Sequence[str]:
        """Return declared dotted config paths targeted by aliases."""
        return tuple(self._aliases)

    def fetch(self) -> Mapping[str, Any]:
        """Read and nest the .env file, raising SourceNotFoundError if required and absent.

        Propagates ImportError when confiq[dotenv] is missing and wraps read/decode errors in SourceError.
        """
        if not self._path.exists():
            if self._required:
                raise SourceNotFoundError(self.name, "file not found")
            return {}
        dotenv_module: ModuleType = import_optional("dotenv", extra="dotenv")
        values: dict[str, str | None] = self._load_dotenv_values(dotenv_module)
        return flat_to_nested(
            values,
            prefix=self._prefix,
            delimiter=self._delimiter,
            aliases=self._aliases,
        )

    def _load_dotenv_values(self, dotenv_module: ModuleType) -> dict[str, str | None]:
        """Call python-dotenv's dotenv_values and validate its returned mapping shape."""
        dotenv_values_fn: object = getattr(dotenv_module, "dotenv_values", None)
        if not callable(dotenv_values_fn):
            raise SourceError(self.name, "installed dotenv module does not expose callable dotenv_values()")
        try:
            raw_values: object = dotenv_values_fn(self._path)
        except (OSError, UnicodeDecodeError) as error:
            raise SourceError(self.name, str(error)) from error
        if not is_object_mapping(raw_values):
            raise SourceError(
                self.name,
                f"dotenv_values() returned unexpected type {type(raw_values).__name__}",
            )
        validated: dict[str, str | None] = {}
        for key, value in raw_values.items():
            if not isinstance(key, str) or (value is not None and not isinstance(value, str)):
                raise SourceError(
                    self.name,
                    f"dotenv_values() returned non-string entry ({key!r}: {type(value).__name__})",
                )
            validated[key] = value
        return validated
