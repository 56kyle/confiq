"""File-suffix loader registry for FileSource dispatch (ADR 0042)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from confiq.loader._json import JsonLoader
from confiq.loader._toml import TomlLoader
from confiq.loader._yaml import YamlLoader


if TYPE_CHECKING:
    from confiq.loader._loader import Loader


_LOADER_CLASSES: tuple[type[Loader], ...] = (JsonLoader, TomlLoader, YamlLoader)


def _build_default_loaders() -> dict[str, Loader]:
    """Instantiate built-in stateless loaders and index them by lowercase suffix."""
    registry: dict[str, Loader] = {}
    for loader_class in _LOADER_CLASSES:
        instance: Loader = loader_class()
        for suffix in instance.suffixes:
            registry[suffix] = instance
    return registry


_DEFAULT_LOADERS: dict[str, Loader] = _build_default_loaders()


def default_loaders() -> dict[str, Loader]:
    """Return a mutable copy of the built-in suffix-to-loader registry (ADR 0042)."""
    return dict(_DEFAULT_LOADERS)


def loader_for_suffix(suffix: str) -> Loader | None:
    """Return the built-in loader for *suffix* (case-insensitive), or None if unrecognized."""
    return _DEFAULT_LOADERS.get(suffix.lower())
