"""Environment variable configuration source (ADR 0048, 0064, 0065, 0066)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from typing import Any

from confiq.source._env_mapping import flat_to_nested
from confiq.source._env_mapping import parse_aliases
from confiq.source._env_mapping import validate_delimiter
from confiq.source._env_mapping import validate_optional_prefix
from confiq.source._env_mapping import warn_trailing_prefix_delimiter


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


_EMPTY_PREFIX_MESSAGE: str = (
    "EnvSource prefix must not be empty; pass a non-empty prefix (e.g. EnvSource('APP')) "
    "or prefix=None with explicit aliases to avoid scanning ambient host environment variables."
)
_NO_SELECTOR_MESSAGE: str = (
    "EnvSource requires a non-empty prefix or at least one alias; "
    "pass a prefix (e.g. EnvSource('APP')) or aliases (e.g. EnvSource(aliases={'port': 'PORT'}))."
)


class EnvSource:
    """Read environment variables from ``os.environ`` via a namespace prefix, explicit aliases, or both.

    With ``prefix="APP"`` and the default ``delimiter="__"``, ``APP__HOST`` maps to ``host``
    and ``APP__DATABASE__HOST`` maps to ``database.host``. Pass ``prefix=None`` (the default)
    with explicit ``aliases`` (``{"database.url": "DATABASE_URL"}``) or call
    ``EnvSource.from_vars("DATABASE_URL", "PORT", ...)`` to read only named unprefixed
    environment variables without scanning ambient host variables. Empty prefixes
    (``prefix=""``) are rejected to prevent accidental ingestion of unrelated OS variables.
    """

    def __init__(
        self,
        prefix: str | None = None,
        delimiter: str = "__",
        *,
        aliases: Mapping[str, str] | None = None,
        profile: str | None = None,
    ) -> None:
        """Create an environment-variable source.

        Args:
            prefix: Namespace prefix matched before *delimiter* (e.g. ``"APP"`` matches
                ``APP__FIELD``), or None to read only declared *aliases* without scanning
                ambient ``os.environ``. Raises ValueError if ``""``, or if None without
                *aliases*. Emits a UserWarning if *prefix* ends with delimiter characters
                such as ``"APP_"``.
            delimiter: Non-empty separator between prefix and nested path segments
                (defaults to ``"__"``). Raises ValueError if empty.
            aliases: Optional mapping from dotted config leaf paths to external env var
                names, e.g. ``{"database.url": "DATABASE_URL"}``. Aliased variables are
                excluded from the convention scan and win over prefix-matched variables
                at the same path.
            profile: Optional profile tag restricting participation to that profile.
        """
        validate_optional_prefix(prefix)
        validate_delimiter(delimiter)
        if prefix == "":
            raise ValueError(_EMPTY_PREFIX_MESSAGE)
        copied_aliases: dict[str, str] = parse_aliases(aliases)
        if prefix is None and not copied_aliases:
            raise ValueError(_NO_SELECTOR_MESSAGE)
        warn_trailing_prefix_delimiter(prefix, delimiter)
        self._prefix: str | None = prefix
        self._delimiter: str = delimiter
        self._aliases: dict[str, str] = copied_aliases
        self.profile: str | None = profile

    @classmethod
    def from_vars(
        cls,
        *names: str,
        delimiter: str = "__",
        aliases: Mapping[str, str] | None = None,
        profile: str | None = None,
    ) -> EnvSource:
        """Create an aliases-only EnvSource from explicit environment variable *names* (ADR 0066).

        Each name splits on *delimiter* and lowercases into a dotted config path (for
        example, ``"DATABASE_URL"`` maps to ``database_url`` and ``"DATABASE__HOST"`` maps
        to ``database.host``). Optional *aliases* override derived entries at the same path
        or add non-matching mappings. Never scans ambient ``os.environ``.
        """
        validate_delimiter(delimiter)
        derived: dict[str, str] = _derive_var_aliases(names, delimiter=delimiter)
        explicit: dict[str, str] = parse_aliases(aliases)
        combined: dict[str, str] = {**derived, **explicit}
        return cls(prefix=None, delimiter=delimiter, aliases=combined, profile=profile)

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return "env:aliases" if self._prefix is None else f"env:{self._prefix}"

    @property
    def aliases(self) -> Mapping[str, str]:
        """Return a copy of the declared ``{dotted_config_path: env_var_name}`` alias map."""
        return dict(self._aliases)

    @property
    def alias_targets(self) -> Sequence[str]:
        """Return declared dotted config paths targeted by aliases."""
        return tuple(self._aliases)

    def fetch(self) -> Mapping[str, Any]:
        """Read matching variables from os.environ and translate them into nested paths (ADR 0048, 0065)."""
        environment: dict[str, str] = self._read_environment()
        return flat_to_nested(
            environment,
            prefix=self._prefix,
            delimiter=self._delimiter,
            aliases=self._aliases,
        )

    def _read_environment(self) -> dict[str, str]:
        """Read only declared alias names when prefix is None, otherwise snapshot os.environ."""
        if self._prefix is None:
            selected: dict[str, str] = {}
            for env_name in self._aliases.values():
                value: str | None = os.environ.get(env_name)
                if value is not None:
                    selected[env_name] = value
            return selected
        return dict(os.environ)


def _derive_var_aliases(names: Sequence[object], *, delimiter: str) -> dict[str, str]:
    """Derive ``{dotted_config_path: env_var_name}`` aliases from explicit variable *names*."""
    derived: dict[str, str] = {}
    for var_name in names:
        if not isinstance(var_name, str):
            raise TypeError(f"variable name must be str, got {type(var_name).__name__}")
        segments: list[str] = [segment.lower() for segment in var_name.split(delimiter)]
        if not var_name or "" in segments:
            raise ValueError(f"variable name must not be empty or contain empty segments, got {var_name!r}")
        if any("." in segment for segment in segments):
            raise ValueError(
                f"variable name {var_name!r} contains '.' outside delimiter {delimiter!r}; "
                + f"pass explicit aliases={{'dotted.path': {var_name!r}}} instead.",
            )
        target_path: str = ".".join(segments)
        if target_path in derived:
            raise ValueError(f"duplicate config path {target_path!r} derived from variable {var_name!r}")
        derived[target_path] = var_name
    return derived
