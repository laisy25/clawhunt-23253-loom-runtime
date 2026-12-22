"""The LOOM runtime: deterministic cooperative scheduling (starter).

This starter implementation favours directness over speed.  The ready queue is
a plain list popped from the front, pending timers are rescanned linearly to
find the earliest deadline, joiners are found by scanning every task, scope
completion is recomputed from the child list on every finish, and channel
waiters are searched and removed linearly.  All of that is correct, but the
cost grows quickly with the number of tasks, timers, messages and
cancellations.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Callable

from .channels import Channel
from .config import RuntimeConfig
from .context import _set_current, current_task
from .errors import (
    Cancelled,
    ChannelClosed,
    DeadlockError,
    InvalidStateError,
    ScopeFailed,
)
from .requests import (
    CheckCancelledRequest,
    JoinRequest,
    RecvRequest,
    ScopeJoinRequest,
    SendRequest,
    SleepRequest,
    YieldNowRequest,
)
from .scope import Scope
from .tasks import TaskHandle, TaskStatus
from .trace import TraceLog


class _TimerEntry:
    """One pending ``sleep`` timer."""

    __slots__ = ("task", "deadline", "seq", "active")

    def __init__(self, task: TaskHandle, deadline: int, seq: int) -> None:
        self.task = task
        self.deadline = deadline
        self.seq = seq
        self.active = True


@dataclass(frozen=True)
class RuntimeStats:
    """Immutable snapshot of a runtime's cumulative counters."""

    tasks_submitted: int
    tasks_completed: int
    tasks_failed: int
    tasks_cancelled: int
    timers_scheduled: int
    timers_fired: int
    messages_sent: int
    messages_received: int
    scheduler_steps: int


@dataclass
class _Counters:
    """Mutable counters backing :meth:`Runtime.stats`."""

    tasks_submitted: int = 0
    timers_scheduled: int = 0
    timers_fired: int = 0
    messages_sent: int = 0
    messages_received: int = 0
    scheduler_steps: int = 0


class Runtime:
    """A deterministic, single-threaded, cooperative concurrent runtime.

    Tasks are generator functions; they run one at a time in FIFO ready order
    and suspend by yielding a request.  Time is virtual: ``sleep`` advances the
    clock only when no task is ready.  See ``docs/SPEC.md`` for the complete
    behavioural contract.
    """

    def __init__(self, config: RuntimeConfig | None = None) -> None:
        """Create a runtime; ``config`` defaults to ``RuntimeConfig()``."""
        if config is None:
            config = RuntimeConfig()
        if not isinstance(config, RuntimeConfig):
            raise TypeError("config must be a RuntimeConfig or None")
        self._config = config
        self._trace = TraceLog(config.trace)
        self._now_us = 0
        self._timer_seq = 0
        self._wait_seq = 0
        self._ready: list[TaskHandle] = []
        self._timers: list[_TimerEntry] = []
        self._tasks: list[TaskHandle] = []
        self._next_task_id = 1
        self._next_scope_id = 1
        self._next_channel_id = 1
        self._running = False
        self._stats = _Counters()

    @property
    def now(self) -> float:
        """Current virtual time in seconds."""
        return self._now_us / 1_000_000

    @property
    def now_us(self) -> int:
        """Current virtual time in integer microseconds."""
        return self._now_us

    def submit(
        self, fn: Callable[..., Any], *args: Any, name: str | None = None
    ) -> TaskHandle:
        """Submit ``fn(*args)`` as a new task and return its handle."""
        if not callable(fn):
            raise TypeError("fn must be callable")
        return self._create_task(fn, args, name, None)

    def run(self, fn: Callable[..., Any], *args: Any, name: str | None = None) -> Any:
        """Submit ``fn`` as a root task, drive the runtime until idle, return its value.

        Raises the root task's exception (or ``Cancelled``) if it did not
        succeed, and ``DeadlockError`` if the runtime becomes quiescent with
        unfinished tasks.
        """
        if self._running:
            raise InvalidStateError("runtime is already running")
        root = self.submit(fn, *args, name=name)
        self._running = True
        try:
            self._drive()
        finally:
            self._running = False
        return root.result()

    def run_until_idle(self) -> None:
        """Drive the scheduler until no task is ready and no timer is pending.

        Raises ``DeadlockError`` when unfinished tasks remain blocked.
        """
        if self._running:
            raise InvalidStateError("runtime is already running")
        self._running = True
        try:
            self._drive()
        finally:
            self._running = False

    def create_scope(self, name: str | None = None) -> Scope:
        """Create a structured-concurrency scope owned by the current task, if any."""
        scope_id = self._next_scope_id
        self._next_scope_id += 1
        if name is None:
            name = f"scope-{scope_id}"
        elif not isinstance(name, str):
            raise TypeError("scope name must be a string")
        owner = current_task() if self._running else None
        scope = Scope(self, scope_id, name, owner)
        if owner is not None:
            owner._owned_scopes.append(scope)
            if owner._cancel_requested:
                self._cancel_scope(scope)
        return scope

    def stats(self) -> RuntimeStats:
        """Return a snapshot of the runtime's cumulative counters."""
        completed = sum(1 for task in self._tasks if task._status is TaskStatus.SUCCEEDED)
        failed = sum(1 for task in self._tasks if task._status is TaskStatus.FAILED)
        cancelled = sum(1 for task in self._tasks if task._status is TaskStatus.CANCELLED)
        return RuntimeStats(
            tasks_submitted=self._stats.tasks_submitted,
            tasks_completed=completed,
            tasks_failed=failed,
            tasks_cancelled=cancelled,
            timers_scheduled=self._stats.timers_scheduled,
            timers_fired=self._stats.timers_fired,
            messages_sent=self._stats.messages_sent,
            messages_received=self._stats.messages_received,
            scheduler_steps=self._stats.scheduler_steps,
        )

    def trace(self) -> tuple[str, ...]:
        """Return the recorded canonical event trace lines."""
        return self._trace.lines()

    def trace_digest(self) -> str:
        """Return the SHA-256 hex digest of the recorded trace."""
        return self._trace.digest()

    # -- internal helpers -------------------------------------------------

    def _record(self, kind: str, detail: str) -> None:
        self._trace.record(self._now_us, kind, detail)

    def _create_task(
        self,
        fn: Callable[..., Any],
        args: tuple[Any, ...],
        name: str | None,
        scope: Scope | None,
    ) -> TaskHandle:
        task_id = self._next_task_id
        self._next_task_id += 1
        if name is None:
            name = f"task-{task_id}"
        elif not isinstance(name, str):
            raise TypeError("task name must be a string")
        task = TaskHandle(self, task_id, name, fn, args, scope)
        self._tasks.append(task)
        self._stats.tasks_submitted += 1
        if scope is not None:
            scope._children.append(task)
            scope._remaining += 1
        self._ready.append(task)
        return task

    def _drive(self) -> None:
        while True:
            if self._ready:
                task = self._ready.pop(0)
                if task._done:
                    continue
                self._stats.scheduler_steps += 1
                self._step(task)
                continue
            due = self._pop_due_timers()
            if due is not None:
                deadline, entries = due
                self._now_us = deadline
                for entry in entries:
                    self._stats.timers_fired += 1
                    self._record("timer.fire", f"t{entry.task.id}")
                    self._wake(entry.task, value=None)
                continue
            pending = tuple(task.id for task in self._tasks if not task._done)
            if pending:
                raise DeadlockError(pending)
            return

    def _pop_due_timers(self) -> tuple[int, list[_TimerEntry]] | None:
        if not self._timers:
            return None
        earliest = min(self._timers, key=lambda entry: (entry.deadline, entry.seq))
        deadline = earliest.deadline
        due = [entry for entry in self._timers if entry.deadline == deadline]
        due.sort(key=lambda entry: entry.seq)
        for entry in due:
            self._timers.remove(entry)
        return deadline, due

    def _step(self, task: TaskHandle) -> None:
        self._set_current(task)
        task._executing = True
        try:
            resume = self._begin_or_resume(task)
            if resume is None:
                return
            send_value, send_exc = resume
            while True:
                try:
                    if send_exc is not None:
                        yielded = task._gen.throw(send_exc)
                        send_exc = None
                    else:
                        yielded = task._gen.send(send_value)
                        send_value = None
                except StopIteration as stop:
                    self._finish(task, "ok", value=stop.value)
                    return
                except Cancelled as exc:
                    self._finish(task, "cancelled", exc=exc)
                    return
                except BaseException as exc:
                    self._finish(task, "fail", exc=exc)
                    return
                if task._cancel_requested:
                    send_exc = Cancelled(task.id, task.name)
                    send_value = None
                    continue
                action, payload = self._handle_request(task, yielded)
                if action == "block":
                    return
                if action == "raise":
                    send_exc = payload
                    send_value = None
                else:
                    send_value = payload
                    send_exc = None
        finally:
            task._executing = False
            self._set_current(None)

    def _set_current(self, task: TaskHandle | None) -> None:
        _set_current(task)

    def _begin_or_resume(
        self, task: TaskHandle
    ) -> tuple[Any, BaseException | None] | None:
        if task._status is TaskStatus.PENDING:
            task._status = TaskStatus.RUNNING
            self._record("task.start", f"t{task.id} {task.name}")
            try:
                generator = task._fn(*task._args)
            except Cancelled as exc:
                self._finish(task, "cancelled", exc=exc)
                return None
            except BaseException as exc:
                self._finish(task, "fail", exc=exc)
                return None
            if not inspect.isgenerator(generator):
                error = InvalidStateError("task function must return a generator")
                self._finish(task, "fail", exc=error)
                return None
            task._gen = generator
            return (None, None)
        kind = task._resume_kind
        task._resume_kind = "none"
        value = task._pending_value
        error = task._pending_exc
        task._pending_value = None
        task._pending_exc = None
        if kind == "exc":
            return (None, error)
        if kind == "value":
            return (value, None)
        return (None, None)

    def _handle_request(self, task: TaskHandle, request: Any) -> tuple[str, Any]:
        if isinstance(request, SleepRequest):
            return self._handle_sleep(task, request)
        if isinstance(request, YieldNowRequest):
            task._wait = None
            task._resume_kind = "yield"
            self._ready.append(task)
            return ("block", None)
        if isinstance(request, CheckCancelledRequest):
            return ("continue", None)
        if isinstance(request, SendRequest):
            return self._handle_send(task, request.channel, request.item)
        if isinstance(request, RecvRequest):
            return self._handle_recv(task, request.channel)
        if isinstance(request, JoinRequest):
            return self._handle_join(task, request.handle)
        if isinstance(request, ScopeJoinRequest):
            return self._handle_scope_join(task, request.scope)
        error = InvalidStateError(f"unsupported request: {type(request).__name__}")
        return ("raise", error)

    def _handle_sleep(self, task: TaskHandle, request: SleepRequest) -> tuple[str, Any]:
        delay_us = int(round(request.seconds * 1_000_000))
        deadline = self._now_us + delay_us
        seq = self._timer_seq
        self._timer_seq += 1
        entry = _TimerEntry(task, deadline, seq)
        self._timers.append(entry)
        self._stats.timers_scheduled += 1
        task._wait = ("sleep", entry)
        return ("block", None)

    def _bind_channel(self, channel: Channel) -> None:
        if channel._runtime is None:
            channel._runtime = self
            channel._id = self._next_channel_id
            self._next_channel_id += 1
        elif channel._runtime is not self:
            raise InvalidStateError("channel belongs to another runtime")

    def _handle_send(
        self, task: TaskHandle, channel: Channel, item: Any
    ) -> tuple[str, Any]:
        try:
            self._bind_channel(channel)
        except InvalidStateError as exc:
            return ("raise", exc)
        if channel._closed:
            return ("raise", ChannelClosed(channel._id))
        if channel._capacity == 0 or len(channel._buffer) < channel._capacity:
            channel._append(item)
            self._stats.messages_sent += 1
            self._record("ch.send", f"t{task.id} c{channel._id}")
            receiver = self._first_channel_waiter(channel, "recv")
            if receiver is not None:
                receiver._wait = None
                delivered = channel._pop_front()
                self._stats.messages_received += 1
                self._record("ch.recv", f"t{receiver.id} c{channel._id}")
                self._wake(receiver, value=delivered)
            return ("continue", None)
        self._wait_seq += 1
        task._wait = ("send", channel, item, self._wait_seq)
        return ("block", None)

    def _handle_recv(self, task: TaskHandle, channel: Channel) -> tuple[str, Any]:
        try:
            self._bind_channel(channel)
        except InvalidStateError as exc:
            return ("raise", exc)
        if channel._buffer:
            item = channel._pop_front()
            self._stats.messages_received += 1
            self._record("ch.recv", f"t{task.id} c{channel._id}")
            sender = self._first_channel_waiter(channel, "send")
            if sender is not None:
                sender_item = sender._wait[2]
                sender._wait = None
                channel._append(sender_item)
                self._stats.messages_sent += 1
                self._record("ch.send", f"t{sender.id} c{channel._id}")
                self._wake(sender, value=None)
            return ("continue", item)
        if channel._closed:
            return ("raise", ChannelClosed(channel._id))
        self._wait_seq += 1
        task._wait = ("recv", channel, self._wait_seq)
        return ("block", None)

    def _first_channel_waiter(self, channel: Channel, kind: str) -> TaskHandle | None:
        best: TaskHandle | None = None
        best_seq = 0
        seq_index = 3 if kind == "send" else 2
        for other in self._tasks:
            if other._done or other._wait is None:
                continue
            wait = other._wait
            if wait[0] != kind or wait[1] is not channel:
                continue
            seq = wait[seq_index]
            if best is None or seq < best_seq:
                best = other
                best_seq = seq
        return best

    def _close_channel(self, channel: Channel) -> None:
        if channel._closed:
            return
        self._bind_channel(channel)
        channel._closed = True
        self._record("ch.close", f"c{channel._id}")
        receivers = [
            other
            for other in self._tasks
            if not other._done
            and other._wait is not None
            and other._wait[0] == "recv"
            and other._wait[1] is channel
        ]
        receivers.sort(key=lambda other: other._wait[2])
        for other in receivers:
            other._wait = None
            self._wake(other, exc=ChannelClosed(channel._id))
        senders = [
            other
            for other in self._tasks
            if not other._done
            and other._wait is not None
            and other._wait[0] == "send"
            and other._wait[1] is channel
        ]
        senders.sort(key=lambda other: other._wait[2])
        for other in senders:
            other._wait = None
            self._wake(other, exc=ChannelClosed(channel._id))

    def _handle_join(self, task: TaskHandle, handle: TaskHandle) -> tuple[str, Any]:
        if handle._runtime is not self:
            return ("raise", InvalidStateError("task belongs to another runtime"))
        if handle is task:
            return ("raise", InvalidStateError("join() cannot target the current task"))
        if handle._done:
            return self._outcome_of(handle)
        task._wait = ("join", handle)
        return ("block", None)

    def _outcome_of(self, target: TaskHandle) -> tuple[str, Any]:
        if target._status is TaskStatus.SUCCEEDED:
            return ("continue", target._value)
        return ("raise", target._exc)

    def _handle_scope_join(self, task: TaskHandle, scope: Scope) -> tuple[str, Any]:
        if scope._runtime is not self:
            return ("raise", InvalidStateError("scope belongs to another runtime"))
        if scope._completed:
            if scope._failed:
                return ("raise", scope._outcome)
            return ("continue", list(scope._outcome))
        task._wait = ("scope", scope)
        return ("block", None)

    def _wake(
        self,
        task: TaskHandle,
        value: Any = None,
        exc: BaseException | None = None,
    ) -> None:
        task._wait = None
        if exc is not None:
            task._resume_kind = "exc"
            task._pending_exc = exc
            task._pending_value = None
        else:
            task._resume_kind = "value"
            task._pending_value = value
            task._pending_exc = None
        self._ready.append(task)

    def _request_cancel(self, task: TaskHandle) -> bool:
        if task._done:
            return False
        if task._cancel_requested:
            return True
        task._cancel_requested = True
        self._record("task.cancel", f"t{task.id}")
        for scope in task._owned_scopes:
            if not scope._completed:
                self._cancel_scope(scope)
        if task._status is TaskStatus.PENDING:
            self._finish(task, "cancelled", exc=Cancelled(task.id, task.name))
            return True
        if task._executing:
            return True
        wait = task._wait
        if wait is not None:
            task._wait = None
            if wait[0] == "sleep":
                self._timers.remove(wait[1])
            self._wake(task, exc=Cancelled(task.id, task.name))
            return True
        if task._resume_kind == "yield":
            task._resume_kind = "exc"
            task._pending_exc = Cancelled(task.id, task.name)
            task._pending_value = None
        return True

    def _cancel_scope(self, scope: Scope) -> None:
        if scope._completed or scope._cancel_requested:
            return
        scope._cancel_requested = True
        self._record("scope.cancel", f"s{scope.id}")
        for child in self._tasks:
            if child._scope is scope and not child._done:
                self._request_cancel(child)
        if scope._remaining == 0 and not scope._completed:
            self._complete_scope(scope)

    def _finish(
        self,
        task: TaskHandle,
        outcome: str,
        value: Any = None,
        exc: BaseException | None = None,
    ) -> None:
        if outcome == "ok":
            task._status = TaskStatus.SUCCEEDED
            task._value = value
            task._exc = None
            suffix = "ok"
        elif outcome == "cancelled":
            task._status = TaskStatus.CANCELLED
            task._exc = exc if exc is not None else Cancelled(task.id, task.name)
            suffix = "cancelled"
        else:
            task._status = TaskStatus.FAILED
            task._exc = exc
            suffix = f"fail:{type(exc).__name__}"
        task._done = True
        task._wait = None
        task._gen = None
        self._record("task.finish", f"t{task.id} {suffix}")
        for scope in task._owned_scopes:
            if not scope._completed:
                self._cancel_scope(scope)
        self._wake_task_joiners(task)
        if task._scope is not None:
            self._on_child_finished(task._scope, task)

    def _wake_task_joiners(self, task: TaskHandle) -> None:
        for other in self._tasks:
            if other._done:
                continue
            wait = other._wait
            if wait is None or wait[0] != "join" or wait[1] is not task:
                continue
            other._wait = None
            if task._status is TaskStatus.SUCCEEDED:
                self._wake(other, value=task._value)
            else:
                self._wake(other, exc=task._exc)

    def _on_child_finished(self, scope: Scope, child: TaskHandle) -> None:
        scope._remaining = sum(1 for item in scope._children if not item._done)
        if child._status is TaskStatus.FAILED and not scope._failed_seen:
            scope._failed_seen = True
            self._record("scope.fail", f"s{scope.id} t{child.id}")
            self._cancel_scope(scope)
        if scope._remaining == 0:
            self._complete_scope(scope)

    def _complete_scope(self, scope: Scope) -> None:
        if scope._completed:
            return
        scope._completed = True
        errors = tuple(
            child._exc for child in scope._children if child._status is TaskStatus.FAILED
        )
        cancelled = sum(
            1 for child in scope._children if child._status is TaskStatus.CANCELLED
        )
        if errors or cancelled or scope._cancel_requested:
            scope._failed = True
            scope._outcome = ScopeFailed(scope.name, errors, cancelled)
        else:
            scope._outcome = [child._value for child in scope._children]
        for other in self._tasks:
            if other._done:
                continue
            wait = other._wait
            if wait is None or wait[0] != "scope" or wait[1] is not scope:
                continue
            other._wait = None
            if scope._failed:
                self._wake(other, exc=scope._outcome)
            else:
                self._wake(other, value=list(scope._outcome))
