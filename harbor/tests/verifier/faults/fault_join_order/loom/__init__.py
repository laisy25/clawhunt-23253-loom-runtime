"""LOOM — a deterministic cooperative concurrent task runtime.

Public API::

    Runtime, RuntimeConfig, TaskHandle, TaskStatus, Scope, Channel
    sleep, yield_now, check_cancelled, join, current_task
    LoomError, Cancelled, ChannelClosed, ScopeFailed, DeadlockError,
    TaskNotDone, InvalidStateError

The behavioural contract lives in ``docs/SPEC.md``.
"""

from __future__ import annotations

from .channels import Channel
from .config import RuntimeConfig
from .context import current_task
from .errors import (
    Cancelled,
    ChannelClosed,
    DeadlockError,
    InvalidStateError,
    LoomError,
    ScopeFailed,
    TaskNotDone,
)
from .requests import check_cancelled, join, sleep, yield_now
from .runtime import Runtime, RuntimeStats
from .scope import Scope
from .tasks import TaskHandle, TaskStatus

__all__ = [
    "Cancelled",
    "Channel",
    "ChannelClosed",
    "DeadlockError",
    "InvalidStateError",
    "LoomError",
    "Runtime",
    "RuntimeConfig",
    "RuntimeStats",
    "Scope",
    "ScopeFailed",
    "TaskHandle",
    "TaskNotDone",
    "TaskStatus",
    "check_cancelled",
    "current_task",
    "join",
    "sleep",
    "yield_now",
]
