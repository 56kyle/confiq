"""Dotenv (.env) file configuration source (confiq[dotenv])."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

from confiq._imports import import_optional
from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.source._env_mapping import flat_to_nested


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
        self._path: Path = Path(path)
        self._aliases: dict[str, str] = dict(aliases or {})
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
        try:
            values: dict[str, str | None] = cast(
                "dict[str, str | None]",
                dotenv_module.dotenv_values(self._path),  # pyright: ignore[reportAny]  # optional-dep module attr is Any
            )
        except (OSError, UnicodeDecodeError) as error:
            raise SourceError(self.name, str(error)) from error
        return flat_to_nested(values, prefix="", delimiter=_DELIMITER, aliases=self._aliases)
