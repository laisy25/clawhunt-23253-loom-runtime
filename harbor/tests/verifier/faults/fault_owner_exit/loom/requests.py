"""Suspension requests yielded by LOOM tasks.

A task body is a generator.  Every ``yield`` must yield one of the request
objects defined here, created through the helper functions (``sleep``,
``yield_now``, ``check_cancelled``, ``join``) or through ``Channel.send``,
``Channel.recv`` and ``Scope.join``.  The value sent back into the generator is
defined per request in ``docs/SPEC.md``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .tasks import TaskHandle

if TYPE_CHECKING:
    from .channels import Channel
    from .scope import Scope


class Request:
    """Base class for every LOOM suspension request."""


@dataclass(frozen=True)
class SleepRequest(Request):
    """Suspend the current task for ``seconds`` of virtual time."""

    seconds: float


@dataclass(frozen=True)
class YieldNowRequest(Request):
    """Re-queue the current task at the back of the ready queue."""


@dataclass(frozen=True)
class CheckCancelledRequest(Request):
    """Cancellation checkpoint that never blocks."""


@dataclass(frozen=True)
class JoinRequest(Request):
    """Wait for ``handle`` to finish and adopt its outcome."""

    handle: TaskHandle


@dataclass(frozen=True)
class SendRequest(Request):
    """Send ``item`` on ``channel``."""

    channel: "Channel"
    item: Any


@dataclass(frozen=True)
class RecvRequest(Request):
    """Receive the next item from ``channel``."""

    channel: "Channel"


@dataclass(frozen=True)
class ScopeJoinRequest(Request):
    """Wait for every child of ``scope`` and collect their results."""

    scope: "Scope"


def sleep(seconds: float) -> SleepRequest:
    """Return a request that suspends the current task for ``seconds``."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ValueError("sleep seconds must be a finite non-negative number")
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("sleep seconds must be a finite non-negative number")
    return SleepRequest(float(seconds))


def yield_now() -> YieldNowRequest:
    """Return a request that moves the current task to the back of the ready queue."""
    return YieldNowRequest()


def check_cancelled() -> CheckCancelledRequest:
    """Return a checkpoint request that raises ``Cancelled`` if cancellation was requested."""
    return CheckCancelledRequest()


def join(handle: TaskHandle) -> JoinRequest:
    """Return a request that waits for ``handle`` and adopts its outcome."""
    if not isinstance(handle, TaskHandle):
        raise TypeError("join() expects a TaskHandle")
    return JoinRequest(handle)
