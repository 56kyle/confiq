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
from confiq.source._env_mapping import validate_aliases


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence
    from types import ModuleType


_DELIMITER: str = "__"


class DotenvSource:
    """Source that reads a .env file via python-dotenv and nests keys by delimiter (ADR 0040, 0048)."""

    def __init__(
        self,
        path: str | Path = ".env",
        *,
        aliases: Mapping[str, str] | None = None,
        required: bool = False,
        profile: str | None = None,
    ) -> None:
        if not str(path).strip():
            raise ValueError("DotenvSource path must not be empty")
        self._path: Path = Path(path)
        self._aliases: dict[str, str] = dict(aliases or {})
        validate_aliases(self._aliases)
        self._required: bool = required
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"dotenv:{self._path}"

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
                raise SourceNotFoundError(self.name, f"file not found: {self._path}")
            return {}
        dotenv_module: ModuleType = import_optional("dotenv", extra="dotenv")
        values: dict[str, str | None] = self._load_dotenv_values(dotenv_module)
        return flat_to_nested(values, prefix="", delimiter=_DELIMITER, aliases=self._aliases)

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
