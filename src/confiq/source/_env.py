"""Environment variable configuration source."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from typing import Any

from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import validate_aliases


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


class EnvSource:
    """Source that maps prefixed environment variables and aliases to nested config paths (ADR 0048)."""

    def __init__(
        self,
        prefix: str,
        delimiter: str = "__",
        *,
        aliases: Mapping[str, str] | None = None,
        profile: str | None = None,
    ) -> None:
        if not delimiter:
            raise ValueError(EMPTY_DELIMITER_MESSAGE)
        self._prefix: str = prefix
        self._delimiter: str = delimiter
        self._aliases: dict[str, str] = dict(aliases or {})
        validate_aliases(self._aliases)
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"env:{self._prefix}"

    @property
    def alias_targets(self) -> Sequence[str]:
        """Return declared dotted config paths targeted by aliases."""
        return tuple(self._aliases)

    def fetch(self) -> Mapping[str, Any]:
        """Read os.environ, nest prefixed variables, and apply alias overrides (ADR 0048)."""
        environment: dict[str, str] = dict(os.environ)
        return flat_to_nested(
            environment,
            prefix=self._prefix,
            delimiter=self._delimiter,
            aliases=self._aliases,
        )
