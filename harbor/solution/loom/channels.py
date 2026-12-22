"""Channels for the LOOM runtime (optimised implementation).

The buffer is a ``deque`` and the two waiter queues are ``deque`` objects of
``_Waiter`` entries.  Cancelled waiters are marked inactive and skipped lazily,
so blocking, waking and cancellation are all O(1) amortised.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any

from .context import current_task
from .requests import RecvRequest, SendRequest

if TYPE_CHECKING:
    from .runtime import Runtime


class _Waiter:
    """One blocked channel operation, optionally carrying a sender's item."""

    __slots__ = ("task", "item", "active")

    def __init__(self, task: Any, item: Any = None) -> None:
        self.task = task
        self.item = item
        self.active = True


class Channel:
    """A FIFO message channel between tasks of one runtime.

    ``capacity == 0`` means unbounded; a positive capacity bounds the buffer and
    makes ``send`` block while the buffer is full.  A channel is bound to the
    first runtime that uses it.
    """

    def __init__(self, capacity: int = 0) -> None:
        """Create a channel; ``capacity`` must be a non-negative integer."""
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
            raise ValueError("channel capacity must be a non-negative integer")
        self._capacity = capacity
        self._runtime: "Runtime | None" = None
        self._id: int | None = None
        self._closed = False
        self._buffer: deque[Any] = deque()
        self._receivers: deque[_Waiter] = deque()
        self._senders: deque[_Waiter] = deque()

    @property
    def capacity(self) -> int:
        """Configured buffer capacity (0 means unbounded)."""
        return self._capacity

    @property
    def closed(self) -> bool:
        """Whether ``close()`` has been called."""
        return self._closed

    @property
    def id(self) -> int | None:
        """Runtime-assigned channel id, or ``None`` before first use."""
        return self._id

    @property
    def qsize(self) -> int:
        """Number of items currently buffered."""
        return len(self._buffer)

    def send(self, item: Any) -> SendRequest:
        """Return a request that sends ``item``, blocking while the buffer is full."""
        return SendRequest(self, item)

    def recv(self) -> RecvRequest:
        """Return a request that receives the next item, blocking while the buffer is empty."""
        return RecvRequest(self)

    def close(self) -> None:
        """Close the channel; idempotent.

        Waiting receivers are woken with ``ChannelClosed``, waiting senders are
        woken with ``ChannelClosed`` (their items are dropped), and items
        already buffered stay receivable until drained.
        """
        if self._closed:
            return
        runtime = self._runtime
        if runtime is None:
            runtime = current_task()._runtime if current_task() is not None else None
        if runtime is None:
            self._closed = True
            return
        runtime._close_channel(self)

    def _add_receiver(self, waiter: _Waiter) -> None:
        self._receivers.append(waiter)

    def _add_sender(self, waiter: _Waiter) -> None:
        self._senders.append(waiter)

    def _next_receiver(self) -> _Waiter | None:
        while self._receivers:
            waiter = self._receivers.popleft()
            if waiter.active:
                waiter.active = False
                return waiter
        return None

    def _next_sender(self) -> _Waiter | None:
        while self._senders:
            waiter = self._senders.popleft()
            if waiter.active:
                waiter.active = False
                return waiter
        return None

    def _append(self, item: Any) -> None:
        self._buffer.append(item)

    def _pop_front(self) -> Any:
        return self._buffer.popleft()
