"""Module defining LazyConfig, the opt-in lazy proxy for ambient config access."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import Any
from typing import Generic
from typing import NoReturn
from typing import cast

from pydantic import TypeAdapter
from pydantic import ValidationError
from typing_extensions import override

from confiq._hookspecs import make_plugin_manager
from confiq._hookspecs import resolve_schema_adapter
from confiq._load import load
from confiq._merge import FetchedEntry
from confiq._merge import merge_sources
from confiq._resolve import error_may_expose_secret
from confiq._types import T
from confiq.adapter._path_table import secret_paths
from confiq.context import current_override
from confiq.exceptions import ConfigValidationError
from confiq.exceptions import ErrorContext
from confiq.exceptions import join_loc


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping

    from confiq._load import ResolutionSpec
    from confiq.adapter._schema_adapter import SchemaAdapter
    from confiq.source._source import SyncCapable


_NOT_BOUND_MESSAGE = "LazyConfig is not bound: call bind() before dereferencing config."
_BASE_SOURCE_NAME = "base"
_OVERRIDE_SOURCE_NAME = "override"


class _UnboundConfigError(AttributeError):
    """Raised on dereference of an unbound LazyConfig proxy (design.md §8.4).

    Subclasses AttributeError so that hasattr()/getattr()-with-default probes on an
    unbound proxy degrade normally, while a direct value read still raises loudly.
    """


@dataclass(frozen=True)
class _BoundState(Generic[T]):
    """All state established atomically by LazyConfig.bind() and cleared together by reset()."""

    base: T
    adapter: SchemaAdapter[Any]
    secrets: frozenset[str]
    base_mapping: dict[str, Any]
    override_cache: dict[int, tuple[Mapping[str, Any], T]] = field(default_factory=dict)

    def snapshot_for(self, overlay: Mapping[str, Any]) -> T:
        """Return the validated base+overlay snapshot, memoised per overlay identity (ADR 0031)."""
        key = id(overlay)
        cached = self.override_cache.get(key)
        if cached is not None and cached[0] is overlay:
            return cached[1]
        snapshot = self._validate_overlay(overlay)
        self.override_cache[key] = (overlay, snapshot)
        return snapshot

    def _validate_overlay(self, overlay: Mapping[str, Any]) -> T:
        """Merge *overlay* over the base mapping at highest precedence and validate (ADR 0031)."""
        merged = merge_sources(
            [
                FetchedEntry(_BASE_SOURCE_NAME, self.base_mapping),
                FetchedEntry(_OVERRIDE_SOURCE_NAME, dict(overlay)),
            ],
        ).merged
        try:
            return cast("T", self.adapter.validate(merged))
        except ValidationError as error:
            contexts = tuple(
                ErrorContext(field_path=join_loc(detail["loc"]), sources=(_OVERRIDE_SOURCE_NAME,))
                for detail in error.errors()
            )
            if any(error_may_expose_secret(context.field_path, self.secrets) for context in contexts):
                raise ConfigValidationError(contexts, original=None) from None
            raise ConfigValidationError(contexts, original=error) from error


class LazyConfig(Generic[T]):
    """Opt-in lazy proxy for ambient config access (design.md §8.4).

    Usage::

        # myapp/config.py
        config_handle = LazyConfig(settings_spec)
        config = config_handle.value   # typed as T; import this everywhere

        # myapp/__main__.py
        config_handle.bind(cli=TyperSource())

    ``value`` is a stable proxy object: it forwards every attribute to the
    wrapped config value, but first checks context.current_override() so that
    pytest-confiq's override() context manager flows through it transparently.

    ``bind``, ``reset``, and ``bound`` live on the handle, not the proxy, to
    avoid shadowing schema fields of the same names.
    """

    def __init__(
        self,
        spec_builder: Callable[..., ResolutionSpec[T]],
    ) -> None:
        self._spec_builder: Callable[..., ResolutionSpec[T]] = spec_builder
        self._state: _BoundState[T] | None = None
        self._proxy: _LazyProxy[T] = _LazyProxy(self)

    @property
    def value(self) -> T:
        """The lazy proxy, typed as the schema.

        Never raises: the "not bound" error surfaces on proxy dereference, so
        ``config = handle.value`` at import time is always safe.
        """
        return cast("T", self._proxy)

    def bind(self, *, cli: SyncCapable | None = None) -> None:
        """Resolve the base config value once, post-CLI-parse.

        Calls spec_builder(cli=cli) to build the ResolutionSpec, then runs
        load() to produce the base snapshot stored in the handle. All resolution
        runs before state assignment, so a failed bind leaves prior state intact.

        Raises ConfigValidationError (via load) if the base config is invalid,
        and SchemaError if no adapter claims the schema.
        """
        spec = self._spec_builder(cli=cli)
        base = load(spec)
        manager = make_plugin_manager(spec.plugins)
        adapter = resolve_schema_adapter(manager, spec.schema)
        base_mapping = cast("dict[str, Any]", TypeAdapter(spec.schema).dump_python(base))
        self._state = _BoundState(
            base=base,
            adapter=adapter,
            secrets=secret_paths(spec.schema),
            base_mapping=base_mapping,
        )

    def reset(self) -> None:
        """Clear the bound state (used by pytest-confiq between tests)."""
        self._state = None

    @property
    def bound(self) -> bool:
        """True after bind() has been called and before reset() clears it."""
        return self._state is not None

    def _resolve_active_target(self) -> T:
        """Return the active base or override-overlaid snapshot, or refuse if unbound."""
        state = self._state
        if state is None:
            raise _UnboundConfigError(_NOT_BOUND_MESSAGE)
        active_override = current_override()
        return state.base if active_override is None else state.snapshot_for(active_override)

    def _peek_base(self) -> T | None:
        """Return the bound base or None, never raising (for __class__/__repr__ support)."""
        return None if self._state is None else self._state.base


class _LazyProxy(Generic[T]):
    """Internal proxy object returned by LazyConfig.value.

    Forwards every attribute access to the wrapped config value after checking
    context.current_override(). isinstance() works via __class__ forwarding.
    The same proxy instance is returned on every LazyConfig.value access so
    ``from myapp.config import config`` stays a stable reference.
    """

    def __init__(self, handle: LazyConfig[T]) -> None:
        self._handle: LazyConfig[T] = handle

    @override
    def __setattr__(self, name: str, value: object) -> None:
        if name == "_handle":
            super().__setattr__(name, value)
            return
        raise AttributeError("the config proxy is read-only; it forwards reads to the bound config value")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __copy__(self) -> NoReturn:
        raise TypeError("LazyConfig proxy is not copyable; copy config_handle.value's target instead")

    def __getattr__(self, name: str) -> Any:  # pyright: ignore[reportAny]  # transparent proxy: forwards to the Any-typed wrapped value
        target = self._handle._resolve_active_target()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        return getattr(target, name)  # pyright: ignore[reportAny]  # transparent proxy: wrapped value is Any-typed

    @property
    def __class__(self) -> type:  # pyright: ignore[reportIncompatibleMethodOverride]  # transparent proxy: isinstance forwards to the wrapped type
        """Forward isinstance() checks to the wrapped value's class."""
        base = self._handle._peek_base()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        return type(base) if base is not None else _LazyProxy

    @override
    def __repr__(self) -> str:
        base = self._handle._peek_base()  # noqa: SLF001  # proxy is the handle's intimate same-module collaborator
        if base is None:
            return "<LazyConfig value: unbound>"
        return f"<LazyConfig value: bound to {type(base).__name__}>"
