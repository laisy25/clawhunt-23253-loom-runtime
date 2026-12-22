"""Task handles and task status values for the LOOM runtime."""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Any, Callable

from .context import current_task
from .errors import InvalidStateError, TaskNotDone

if TYPE_CHECKING:
    from .runtime import Runtime
    from .scope import Scope


class TaskStatus(Enum):
    """Lifecycle state of a task."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskHandle:
    """Handle to one task submitted to a :class:`loom.Runtime`.

    Handles are returned by ``Runtime.submit``, ``Scope.submit`` and
    ``Runtime.run``.  They are also what ``loom.current_task()`` returns while a
    task body is executing.
    """

    def __init__(
        self,
        runtime: "Runtime",
        task_id: int,
        name: str,
        fn: Callable[..., Any],
        args: tuple[Any, ...],
        scope: "Scope | None",
    ) -> None:
        """Create a pending task; only the runtime should construct handles."""
        self._runtime = runtime
        self._id = task_id
        self._name = name
        self._fn = fn
        self._args = args
        self._scope = scope
        self._status = TaskStatus.PENDING
        self._value: Any = None
        self._exc: BaseException | None = None
        self._gen: Any = None
        self._done = False
        self._wait: object | None = None
        self._wait_id = 0
        self._resume_kind = "none"
        self._pending_value: Any = None
        self._pending_exc: BaseException | None = None
        self._cancel_requested = False
        self._executing = False
        self._owned_scopes: list["Scope"] = []
        self._joiners: list[tuple["TaskHandle", int]] = []

    @property
    def id(self) -> int:
        """Numeric task id, assigned in submission order starting at 1."""
        return self._id

    @property
    def name(self) -> str:
        """Human-readable task name (``task-<id>`` unless given explicitly)."""
        return self._name

    @property
    def scope(self) -> "Scope | None":
        """The scope this task was submitted to, or ``None`` for root tasks."""
        return self._scope

    @property
    def status(self) -> TaskStatus:
        """Current lifecycle status of the task."""
        return self._status

    @property
    def done(self) -> bool:
        """Whether the task has finished (succeeded, failed or was cancelled)."""
        return self._done

    @property
    def cancelled(self) -> bool:
        """Whether the task finished as cancelled."""
        return self._status is TaskStatus.CANCELLED

    def cancel(self) -> bool:
        """Request cancellation of this task.

        Returns ``True`` if the task was unfinished when called (a pending task
        is cancelled immediately; a blocked task is woken with ``Cancelled``; a
        running task observes cancellation at its next checkpoint).  Returns
        ``False`` if the task had already finished.
        """
        if self._done:
            return False
        current = current_task()
        if current is not None and current._runtime is not self._runtime:
            raise InvalidStateError("task belongs to another runtime")
        self._runtime._request_cancel(self)
        return True

    def result(self) -> Any:
        """Return the task's value, or raise its exception.

        Raises ``TaskNotDone`` if the task has not finished yet, ``Cancelled``
        if it was cancelled, or the original exception if it failed.
        """
        if not self._done:
            raise TaskNotDone(self._id)
        if self._status is TaskStatus.SUCCEEDED:
            return self._value
        raise self._exc  # type: ignore[misc]

    def exception(self) -> BaseException | None:
        """Return the task's exception (``Cancelled`` included), or ``None``."""
        if not self._done or self._status is TaskStatus.SUCCEEDED:
            return None
        return self._exc
