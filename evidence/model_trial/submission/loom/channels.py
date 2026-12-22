"""Channels for the LOOM runtime.

Each channel keeps its buffered items in a :class:`collections.deque` and
registers blocked senders and receivers in two FIFO waiter queues, so that
matching the next waiter is O(1) instead of scanning every task.  The runtime
validates each waiter entry against the task's current wait record, which
makes cancelled waiters harmless without eager removal.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any

from .context import current_task
from .requests import RecvRequest, SendRequest

if TYPE_CHECKING:
    from .runtime import Runtime
    from .tasks import TaskHandle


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
        self._send_waiters: deque[tuple["TaskHandle", int]] = deque()
        self._recv_waiters: deque[tuple["TaskHandle", int]] = deque()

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
            current = current_task()
            runtime = current._runtime if current is not None else None
        if runtime is None:
            self._closed = True
            return
        runtime._close_channel(self)

    def _append(self, item: Any) -> None:
        self._buffer.append(item)

    def _pop_front(self) -> Any:
        return self._buffer.popleft()
