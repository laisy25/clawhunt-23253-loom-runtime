"""Exceptions raised by the LOOM concurrent task runtime."""

from __future__ import annotations


class LoomError(Exception):
    """Base class for every error raised by the LOOM runtime."""


class Cancelled(LoomError):
    """Raised inside a task when cancellation was requested for it."""

    def __init__(self, task_id: int, task_name: str) -> None:
        """Create a cancellation error for task ``task_id`` named ``task_name``."""
        self.task = task_id
        self.task_name = task_name
        super().__init__(f"task t{task_id} cancelled")


class ChannelClosed(LoomError):
    """Raised when sending on, or receiving from, a closed channel."""

    def __init__(self, channel_id: int) -> None:
        """Create a closed-channel error for channel ``channel_id``."""
        self.channel = channel_id
        super().__init__(f"channel c{channel_id} closed")


class ScopeFailed(LoomError):
    """Raised by a scope join when the scope did not finish successfully."""

    def __init__(
        self, scope_name: str, errors: tuple[BaseException, ...], cancelled: int
    ) -> None:
        """Create a failure report for scope ``scope_name``."""
        self.scope = scope_name
        self.errors = errors
        self.cancelled = cancelled
        super().__init__(
            f"scope {scope_name} failed: {len(errors)} error(s), {cancelled} cancelled"
        )


class DeadlockError(LoomError):
    """Raised when the runtime is quiescent but unfinished tasks remain blocked."""

    def __init__(self, pending: tuple[int, ...]) -> None:
        """Create a deadlock report listing the blocked task ids."""
        self.pending = pending
        ids = ", ".join(f"t{task_id}" for task_id in pending)
        super().__init__(f"deadlock: {len(pending)} task(s) blocked: {ids}")


class TaskNotDone(LoomError):
    """Raised by ``TaskHandle.result()`` before the task has finished."""

    def __init__(self, task_id: int) -> None:
        """Create a not-done error for task ``task_id``."""
        self.task = task_id
        super().__init__(f"task t{task_id} is not done")


class InvalidStateError(LoomError):
    """Raised for invalid API usage or for unsupported suspension requests."""
