"""Task-local context for the LOOM runtime."""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tasks import TaskHandle

_CURRENT_TASK: ContextVar["TaskHandle | None"] = ContextVar(
    "loom_current_task", default=None
)


def current_task() -> "TaskHandle | None":
    """Return the task currently executing, or ``None`` outside a task."""
    return _CURRENT_TASK.get()


def _set_current(task: "TaskHandle | None") -> None:
    """Bind (or clear) the task that is currently executing."""
    _CURRENT_TASK.set(task)
