"""Threading primitives for live-reload guards."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from typing_extensions import Self


if TYPE_CHECKING:
    from types import TracebackType


_REENTRY_MESSAGE: str = (
    "reload is already in progress on this handle: a reload subscriber triggered another reload, "
    "or a concurrent reload was attempted from another thread/task. Reloads must not overlap or be "
    "re-entered."
)


class ReentrancyGuard:
    """Non-blocking context manager that raises RuntimeError on reentrant or overlapping reloads.

    A plain non-reentrant lock cannot distinguish reentry from cross-thread contention;
    both raise RuntimeError under the infrequent reload contract (design.md §9.2).
    """

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()

    def __enter__(self) -> Self:
        """Acquire the guard without blocking, or raise RuntimeError if already held."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError(_REENTRY_MESSAGE)
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Release the guard on block exit."""
        self._lock.release()
