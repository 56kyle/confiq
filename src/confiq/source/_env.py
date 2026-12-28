"""Environment variable configuration source."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from typing import Any

from confiq.source._env_mapping import EMPTY_DELIMITER_MESSAGE
from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import validate_aliases
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


class EnvSource:
    """Read environment variables matching ``<PREFIX><delimiter><SECTION><delimiter><FIELD>``.

    With the default ``delimiter="__"`` and ``prefix="APP"``, ``APP__HOST`` maps to ``host``
    and ``APP__DATABASE__HOST`` maps to ``database.host``. Use ``aliases`` to bind legacy
    unprefixed environment variables (``{"database.url": "DATABASE_URL"}`` — dotted config
    path to environment variable name).
    """

    def __init__(
        self,
        prefix: str,
        delimiter: str = "__",
        *,
        aliases: Mapping[str, str] | None = None,
        profile: str | None = None,
    ) -> None:
        """Create an environment-variable source.

        Args:
            prefix: Namespace prefix matched before *delimiter* (e.g. ``"APP"`` matches
                ``APP__FIELD``). Pass ``""`` to inspect all variables. Emits a UserWarning
                if *prefix* ends with delimiter characters such as ``"APP_"``.
            delimiter: Non-empty separator between prefix and nested path segments
                (defaults to ``"__"``). Raises ValueError if empty.
            aliases: Optional mapping from dotted config leaf paths to external env var
                names, e.g. ``{"database.url": "DATABASE_URL"}``. Applied after prefixed
                variables so aliases win at the same path.
            profile: Optional profile tag restricting participation to that profile.
        """
        if not delimiter:
            raise ValueError(EMPTY_DELIMITER_MESSAGE)
        self._prefix: str = prefix
        self._delimiter: str = delimiter
        self._aliases: dict[str, str] = dict(aliases or {})
        validate_aliases(self._aliases)
        warn_trailing_prefix_delimiter(prefix, delimiter)
        self.profile: str | None = profile

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"env:{self._prefix}"

    @property
    def aliases(self) -> Mapping[str, str]:
        """Return a copy of the declared ``{dotted_config_path: env_var_name}`` alias map."""
        return dict(self._aliases)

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
