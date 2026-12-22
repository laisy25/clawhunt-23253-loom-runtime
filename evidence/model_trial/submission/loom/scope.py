"""Structured-concurrency scopes for the LOOM runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from .context import current_task
from .errors import InvalidStateError
from .requests import ScopeJoinRequest

if TYPE_CHECKING:
    from .runtime import Runtime
    from .tasks import TaskHandle


class Scope:
    """A structured-concurrency scope grouping child tasks.

    A scope is created with ``Runtime.create_scope``.  Children are submitted
    with ``Scope.submit``; the owner task waits for them with
    ``yield scope.join()``.  When any child fails, or the scope is cancelled, or
    the owning task finishes, every unfinished child is cancelled and the join
    raises :class:`loom.ScopeFailed`.
    """

    def __init__(
        self, runtime: "Runtime", scope_id: int, name: str, owner: "TaskHandle | None"
    ) -> None:
        """Create an empty scope; only the runtime should construct scopes."""
        self._runtime = runtime
        self._id = scope_id
        self._name = name
        self._owner = owner
        self._children: list["TaskHandle"] = []
        self._joiners: list[tuple["TaskHandle", int]] = []
        self._remaining = 0
        self._completed = False
        self._failed = False
        self._cancel_requested = False
        self._failed_seen = False
        self._outcome: Any = None

    @property
    def id(self) -> int:
        """Numeric scope id, assigned in creation order starting at 1."""
        return self._id

    @property
    def name(self) -> str:
        """Human-readable scope name (``scope-<id>`` unless given explicitly)."""
        return self._name

    @property
    def children(self) -> tuple["TaskHandle", ...]:
        """Child task handles in submission order."""
        return tuple(self._children)

    @property
    def done(self) -> bool:
        """Whether all children finished and the scope outcome is fixed."""
        return self._completed

    @property
    def failed(self) -> bool:
        """Whether the finished scope ended in ``ScopeFailed``."""
        return self._failed

    @property
    def cancelled(self) -> bool:
        """Whether cancellation was requested on this scope."""
        return self._cancel_requested

    def submit(
        self, fn: Callable[..., Any], *args: Any, name: str | None = None
    ) -> "TaskHandle":
        """Submit a generator task as a child of this scope.

        Raises ``InvalidStateError`` once the scope is closed (cancelled,
        failed or completed).
        """
        current = current_task()
        if current is not None and current._runtime is not self._runtime:
            raise InvalidStateError("scope belongs to another runtime")
        if self._completed or self._cancel_requested:
            raise InvalidStateError(f"scope s{self._id} is closed")
        if not callable(fn):
            raise TypeError("fn must be callable")
        return self._runtime._create_task(fn, args, name, self)

    def cancel(self) -> None:
        """Request cancellation of every unfinished child of this scope."""
        current = current_task()
        if current is not None and current._runtime is not self._runtime:
            raise InvalidStateError("scope belongs to another runtime")
        if self._completed:
            return
        self._runtime._cancel_scope(self)

    def join(self) -> ScopeJoinRequest:
        """Return a request that waits for all children and collects their results."""
        return ScopeJoinRequest(self)
