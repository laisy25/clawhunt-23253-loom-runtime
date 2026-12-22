"""Public acceptance tests for the LOOM runtime (protected; do not modify).

These tests pin down the externally observable behaviour defined in
``docs/SPEC.md``: FIFO scheduling, virtual time, channels, structured scopes,
cancellation, deadlock detection, stats and the canonical trace.  The hidden
acceptance suite uses different scenarios, larger workloads and an oracle copy
of the unmodified starter implementation.
"""

from __future__ import annotations

import hashlib

import pytest

import loom


def test_exports_and_error_hierarchy() -> None:
    """All documented public names exist and errors share the LoomError base."""
    for name in (
        "Runtime",
        "RuntimeConfig",
        "RuntimeStats",
        "TaskHandle",
        "TaskStatus",
        "Scope",
        "Channel",
        "LoomError",
        "Cancelled",
        "ChannelClosed",
        "ScopeFailed",
        "DeadlockError",
        "TaskNotDone",
        "InvalidStateError",
        "sleep",
        "yield_now",
        "check_cancelled",
        "join",
        "current_task",
    ):
        assert hasattr(loom, name), f"missing export {name}"
    for name in (
        "Cancelled",
        "ChannelClosed",
        "ScopeFailed",
        "DeadlockError",
        "TaskNotDone",
        "InvalidStateError",
    ):
        assert issubclass(getattr(loom, name), loom.LoomError)
    assert [member.value for member in loom.TaskStatus] == [
        "pending",
        "running",
        "succeeded",
        "failed",
        "cancelled",
    ]


def test_runtime_config_is_immutable() -> None:
    """RuntimeConfig is frozen and Runtime validates the config type."""
    config = loom.RuntimeConfig()
    assert config.trace is True
    with pytest.raises(Exception):
        config.trace = False  # type: ignore[misc]
    with pytest.raises(TypeError):
        loom.Runtime(config=object())  # type: ignore[arg-type]
    quiet = loom.Runtime(loom.RuntimeConfig(trace=False))
    assert quiet.trace() == ()
    assert quiet.trace_digest() == hashlib.sha256(b"").hexdigest()


def test_basic_run_returns_value() -> None:
    """Runtime.run returns the root task's value and the handle is SUCCEEDED."""

    def main(rt: loom.Runtime):
        handle = loom.current_task()
        assert handle is not None
        assert handle.name == "main"
        yield loom.yield_now()
        return 42

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == 42
    assert rt.stats().tasks_submitted == 1
    assert rt.stats().tasks_completed == 1


def test_task_fifo_and_scope_results() -> None:
    """Children run in submission order and scope results keep submission order."""

    def child(value: int):
        yield loom.yield_now()
        return value

    def main(rt: loom.Runtime):
        scope = rt.create_scope("work")
        handles = [scope.submit(child, i, name=f"c{i}") for i in range(5)]
        results = yield scope.join()
        assert [handle.id for handle in handles] == [2, 3, 4, 5, 6]
        assert scope.done and not scope.failed
        return results

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == [0, 1, 2, 3, 4]


def test_yield_now_round_robin() -> None:
    """yield_now puts the task at the back of the ready queue (FIFO)."""
    order: list[str] = []

    def worker(label: str):
        order.append(label + "0")
        yield loom.yield_now()
        order.append(label + "1")
        yield loom.yield_now()
        order.append(label + "2")
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope()
        for label in ("a", "b", "c"):
            scope.submit(worker, label, name=label)
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["a", "b", "c"]
    assert order == ["a0", "b0", "c0", "a1", "b1", "c1", "a2", "b2", "c2"]


def test_sleep_ordering_and_virtual_time() -> None:
    """Sleepers wake in deadline order; virtual time only advances when idle."""
    wake_order: list[str] = []

    def sleeper(label: str, delay: float):
        yield loom.sleep(delay)
        wake_order.append(label)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope()
        scope.submit(sleeper, "A", 0.03, name="a")
        scope.submit(sleeper, "B", 0.01, name="b")
        scope.submit(sleeper, "C", 0.02, name="c")
        results = yield scope.join()
        return results, rt.now_us

    rt = loom.Runtime()
    results, now_us = rt.run(main, rt, name="main")
    assert results == ["A", "B", "C"]
    assert wake_order == ["B", "C", "A"]
    assert now_us == 30000
    assert rt.now == 0.03


def test_sleep_tie_break_by_schedule_order() -> None:
    """Equal deadlines fire in timer-scheduling order and record timer.fire events."""
    wake_order: list[str] = []

    def sleeper(label: str):
        yield loom.sleep(0.01)
        wake_order.append(label)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope()
        scope.submit(sleeper, "first", name="first")
        scope.submit(sleeper, "second", name="second")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["first", "second"]
    assert wake_order == ["first", "second"]
    fires = [line for line in rt.trace() if " timer.fire " in line]
    assert [line.split()[-1] for line in fires] == ["t2", "t3"]
    assert all(line.startswith("000010000 ") for line in fires)


def test_sleep_zero_yields_to_ready_tasks() -> None:
    """sleep(0) is a timer at the current time and runs after ready tasks."""
    order: list[str] = []

    def zero():
        yield loom.sleep(0)
        order.append("zero")
        return "zero"

    def yielding():
        order.append("yield-start")
        yield loom.yield_now()
        order.append("yield-end")
        return "yield"

    def main(rt: loom.Runtime):
        scope = rt.create_scope()
        scope.submit(zero, name="zero")
        scope.submit(yielding, name="yielding")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["zero", "yield"]
    assert order == ["yield-start", "yield-end", "zero"]
    assert rt.now_us == 0


def test_unbounded_channel_fifo() -> None:
    """An unbounded channel preserves FIFO order and send/recv values."""
    received: list[int] = []

    def producer(channel: loom.Channel):
        for value in (1, 2, 3):
            yield channel.send(value)
        return "sent"

    def consumer(channel: loom.Channel):
        for _ in range(3):
            received.append((yield channel.recv()))
        return "done"

    def main(rt: loom.Runtime):
        channel = loom.Channel()
        scope = rt.create_scope()
        scope.submit(producer, channel, name="producer")
        scope.submit(consumer, channel, name="consumer")
        results = yield scope.join()
        assert channel.qsize == 0
        assert channel.id == 1
        return results

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["sent", "done"]
    assert received == [1, 2, 3]


def test_bounded_channel_backpressure() -> None:
    """A full bounded channel blocks the sender until a receiver frees a slot."""
    received: list[int] = []

    def producer(channel: loom.Channel):
        for value in (1, 2, 3):
            yield channel.send(value)
        return "sent"

    def consumer(channel: loom.Channel):
        for _ in range(3):
            received.append((yield channel.recv()))
        return "done"

    def main(rt: loom.Runtime):
        channel = loom.Channel(capacity=1)
        scope = rt.create_scope()
        scope.submit(producer, channel, name="producer")
        scope.submit(consumer, channel, name="consumer")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["sent", "done"]
    assert received == [1, 2, 3]
    events = [line.split()[2:] for line in rt.trace() if " ch." in line]
    assert events == [
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
    ]


def test_channel_close_drains_buffered_items() -> None:
    """close() wakes blocked receivers; buffered items stay receivable afterwards."""
    seen: list[object] = []

    def producer(channel: loom.Channel):
        yield channel.send("a")
        yield channel.send("b")
        channel.close()
        return "closed"

    def consumer(channel: loom.Channel):
        try:
            while True:
                seen.append((yield channel.recv()))
        except loom.ChannelClosed:
            seen.append("closed-error")
            return "consumer-done"

    def main(rt: loom.Runtime):
        channel = loom.Channel()
        scope = rt.create_scope()
        scope.submit(producer, channel, name="producer")
        scope.submit(consumer, channel, name="consumer")
        results = yield scope.join()
        assert channel.closed
        return results

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["closed", "consumer-done"]
    assert seen == ["a", "b", "closed-error"]
    kinds = [line.split()[2] for line in rt.trace()]
    assert kinds.count("ch.close") == 1
    assert kinds.count("ch.send") == 2
    assert kinds.count("ch.recv") == 2


def test_channel_close_wakes_blocked_receiver() -> None:
    """A receiver blocked on an empty channel gets ChannelClosed when it closes."""

    def receiver(channel: loom.Channel):
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            return ("closed", exc.channel)
        return "unexpected"

    def closer(channel: loom.Channel):
        yield loom.sleep(0.005)
        channel.close()
        return "closer"

    def main(rt: loom.Runtime):
        channel = loom.Channel()
        scope = rt.create_scope()
        scope.submit(receiver, channel, name="receiver")
        scope.submit(closer, channel, name="closer")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == [("closed", 1), "closer"]
    events = [line.split()[2] for line in rt.trace() if " ch." in line]
    assert events == ["ch.close"]
    assert rt.stats().tasks_failed == 0
    assert rt.stats().tasks_cancelled == 0
    assert not any("ch.recv" in line for line in rt.trace())


def test_channel_close_wakes_blocked_sender() -> None:
    """A sender blocked on a full channel gets ChannelClosed and its item is dropped."""
    received: list[object] = []

    def producer(channel: loom.Channel):
        yield channel.send("kept")
        try:
            yield channel.send("dropped")
        except loom.ChannelClosed:
            return "send-closed"
        return "unexpected"

    def closer(channel: loom.Channel):
        yield loom.sleep(0.001)
        channel.close()
        return "closer"

    def drainer(channel: loom.Channel):
        yield loom.sleep(0.002)
        received.append((yield channel.recv()))
        try:
            received.append((yield channel.recv()))
        except loom.ChannelClosed:
            received.append("closed-error")
        return "drained"

    def main(rt: loom.Runtime):
        channel = loom.Channel(capacity=1)
        scope = rt.create_scope()
        scope.submit(producer, channel, name="producer")
        scope.submit(closer, channel, name="closer")
        scope.submit(drainer, channel, name="drainer")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["send-closed", "closer", "drained"]
    assert received == ["kept", "closed-error"]


def test_cancel_pending_task_never_starts() -> None:
    """Cancelling a pending task marks it CANCELLED without running its body."""
    ran: list[str] = []

    def body():
        ran.append("ran")
        return 1

    rt = loom.Runtime()
    handle = rt.submit(body, name="victim")
    assert handle.status is loom.TaskStatus.PENDING
    assert handle.cancel() is True
    assert handle.status is loom.TaskStatus.CANCELLED
    assert handle.done and handle.cancelled
    rt.run_until_idle()
    assert ran == []
    assert handle.cancel() is False
    with pytest.raises(loom.Cancelled) as info:
        handle.result()
    assert info.value.task == handle.id
    assert handle.exception() is info.value
    trace = rt.trace()
    assert "task.cancel t1" in trace[0]
    assert "task.finish t1 cancelled" in trace[1]
    assert not any("task.start" in line for line in trace)
    assert rt.stats().tasks_cancelled == 1
    assert rt.stats().tasks_completed == 0


def test_cancel_blocked_sleep_wakes_immediately() -> None:
    """Cancelling a sleeping task wakes it at the current time without firing its timer."""

    def victim():
        yield loom.sleep(0.05)
        return "slept"

    def main(rt: loom.Runtime):
        handle = rt.submit(victim, name="victim")
        yield loom.sleep(0.001)
        assert handle.cancel() is True
        yield loom.sleep(0.001)
        return handle.status, rt.now_us

    rt = loom.Runtime()
    status, now_us = rt.run(main, rt, name="main")
    assert status is loom.TaskStatus.CANCELLED
    assert now_us == 2000
    trace = rt.trace()
    assert not any("timer.fire t2" in line for line in trace)
    assert any("task.cancel t2" in line for line in trace)
    assert any("task.finish t2 cancelled" in line for line in trace)
    assert rt.stats().timers_scheduled == 3
    assert rt.stats().timers_fired == 2


def test_join_handle_success_and_failure() -> None:
    """join() adopts the target's value or re-raises its exception."""

    def good():
        yield loom.sleep(0.001)
        return 7

    def bad():
        yield loom.sleep(0.001)
        raise ValueError("boom")

    def main(rt: loom.Runtime):
        good_handle = rt.submit(good, name="good")
        bad_handle = rt.submit(bad, name="bad")
        value = yield loom.join(good_handle)
        try:
            yield loom.join(bad_handle)
        except ValueError as exc:
            error = ("caught", str(exc))
        else:
            error = ("missing", None)
        return value, error, good_handle.status, bad_handle.status

    rt = loom.Runtime()
    value, error, good_status, bad_status = rt.run(main, rt, name="main")
    assert value == 7
    assert error == ("caught", "boom")
    assert good_status is loom.TaskStatus.SUCCEEDED
    assert bad_status is loom.TaskStatus.FAILED


def test_scope_failure_cancels_siblings() -> None:
    """A failing child fails the scope, cancels siblings and reports ScopeFailed."""
    side_effects: list[str] = []

    def failing():
        yield loom.yield_now()
        raise ValueError("boom")

    def sibling(label: str):
        yield loom.sleep(0.05)
        side_effects.append(label)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("work")
        scope.submit(failing, name="failing")
        scope.submit(sibling, "s1", name="s1")
        scope.submit(sibling, "s2", name="s2")
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return exc.errors, exc.cancelled, exc.scope, scope.failed, scope.cancelled
        return "unexpected"

    rt = loom.Runtime()
    errors, cancelled, scope_name, failed, scope_cancelled = rt.run(main, rt, name="main")
    assert [type(error).__name__ for error in errors] == ["ValueError"]
    assert [str(error) for error in errors] == ["boom"]
    assert cancelled == 2
    assert scope_name == "work"
    assert failed is True and scope_cancelled is True
    assert side_effects == []
    trace = rt.trace()
    assert any("scope.fail s1 t2" in line for line in trace)
    assert any("scope.cancel s1" in line for line in trace)
    assert sum(1 for line in trace if "timer.fire" in line) == 0


def test_scope_cancel_explicit_and_closed_for_submit() -> None:
    """scope.cancel() cancels children, join raises ScopeFailed and submit is refused."""

    def sleeper():
        yield loom.sleep(0.05)
        return "slept"

    def main(rt: loom.Runtime):
        scope = rt.create_scope("work")
        scope.submit(sleeper, name="s1")
        scope.submit(sleeper, name="s2")
        yield loom.sleep(0.001)
        scope.cancel()
        try:
            scope.submit(sleeper, name="late")
        except loom.InvalidStateError as exc:
            refused = str(exc)
        else:
            refused = "not-refused"
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return exc.errors, exc.cancelled, refused, scope.done, scope.failed
        return "unexpected"

    rt = loom.Runtime()
    errors, cancelled, refused, done, failed = rt.run(main, rt, name="main")
    assert errors == ()
    assert cancelled == 2
    assert refused == "scope s1 is closed"
    assert done is True and failed is True
    assert rt.stats().tasks_cancelled == 2
    assert not any("timer.fire t2" in line or "timer.fire t3" in line for line in rt.trace())


def test_owner_cancel_propagates_to_owned_scope() -> None:
    """Cancelling a task cancels the scopes it owns and their children."""
    handles: list[loom.TaskHandle] = []
    seen: list[str] = []

    def grandchild():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            seen.append("grandchild-cancelled")
            raise
        return "grandchild"

    def parent(rt: loom.Runtime):
        inner = rt.create_scope("inner")
        handles.append(inner.submit(grandchild, name="grandchild"))
        try:
            yield inner.join()
        except loom.Cancelled:
            seen.append("parent-cancelled")
            raise
        return "parent-done"

    def main(rt: loom.Runtime):
        scope = rt.create_scope("outer")
        parent_handle = scope.submit(parent, rt, name="parent")
        yield loom.sleep(0.001)
        assert parent_handle.cancel() is True
        try:
            yield loom.join(parent_handle)
        except loom.Cancelled:
            pass
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            outer_cancelled = exc.cancelled
        else:
            outer_cancelled = -1
        return parent_handle.status, handles[0].status, outer_cancelled

    rt = loom.Runtime()
    parent_status, grandchild_status, outer_cancelled = rt.run(main, rt, name="main")
    assert parent_status is loom.TaskStatus.CANCELLED
    assert grandchild_status is loom.TaskStatus.CANCELLED
    assert outer_cancelled == 1
    assert sorted(seen) == ["grandchild-cancelled", "parent-cancelled"]
    assert rt.stats().tasks_cancelled == 2
    trace = rt.trace()
    assert any("scope.cancel s2" in line for line in trace)


def test_deadlock_detection_and_recovery() -> None:
    """A quiescent runtime with blocked tasks raises DeadlockError and can recover."""
    channel = loom.Channel()

    def blocked():
        yield channel.recv()
        return "received"

    rt = loom.Runtime()
    handle = rt.submit(blocked, name="blocked")
    with pytest.raises(loom.DeadlockError) as info:
        rt.run_until_idle()
    assert info.value.pending == (1,)
    assert "deadlock: 1 task(s) blocked: t1" in str(info.value)
    assert handle.cancel() is True
    rt.run_until_idle()
    assert handle.status is loom.TaskStatus.CANCELLED
    assert rt.run_until_idle() is None
    assert rt.stats().tasks_cancelled == 1


def test_non_generator_task_and_unsupported_yield_fail() -> None:
    """Non-generator task bodies and unsupported yield values fail the task."""

    def plain():
        return 5

    def bad_yield():
        yield 42
        return 1

    rt = loom.Runtime()
    first = rt.submit(plain, name="plain")
    second = rt.submit(bad_yield, name="bad-yield")
    rt.run_until_idle()
    assert first.status is loom.TaskStatus.FAILED
    assert isinstance(first.exception(), loom.InvalidStateError)
    assert "must return a generator" in str(first.exception())
    assert second.status is loom.TaskStatus.FAILED
    assert isinstance(second.exception(), loom.InvalidStateError)
    assert "unsupported request: int" in str(second.exception())


def test_invalid_usage_errors() -> None:
    """Misuse raises the documented error types and messages."""
    rt = loom.Runtime()
    with pytest.raises(ValueError):
        loom.sleep(-0.5)
    with pytest.raises(ValueError):
        loom.sleep(float("nan"))
    with pytest.raises(ValueError):
        loom.Channel(-1)
    with pytest.raises(TypeError):
        loom.join("not-a-handle")  # type: ignore[arg-type]

    def self_join():
        try:
            yield loom.join(loom.current_task())
        except loom.InvalidStateError as exc:
            return str(exc)
        return "unexpected"

    def nested_run(inner_rt: loom.Runtime):
        yield loom.check_cancelled()
        try:
            inner_rt.run(self_join)
        except loom.InvalidStateError as exc:
            return str(exc)
        return "unexpected"

    assert rt.run(self_join, name="self-join") == "join() cannot target the current task"
    assert rt.run(nested_run, rt, name="nested") == "runtime is already running"
    handle = rt.submit(self_join, name="pending")
    with pytest.raises(loom.TaskNotDone):
        handle.result()


def test_stats_trace_and_runtime_reuse() -> None:
    """Stats and trace are exact, and a runtime can be reused across runs."""

    def child():
        yield loom.check_cancelled()
        return 1

    def main(rt: loom.Runtime):
        handle = rt.submit(child, name="c")
        return (yield loom.join(handle))

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == 1
    expected = [
        "000000000 000001 task.start t1 main",
        "000000000 000002 task.start t2 c",
        "000000000 000003 task.finish t2 ok",
        "000000000 000004 task.finish t1 ok",
    ]
    assert list(rt.trace()) == expected
    assert rt.trace_digest() == hashlib.sha256("\n".join(expected).encode()).hexdigest()
    stats = rt.stats()
    assert stats.tasks_submitted == 2
    assert stats.tasks_completed == 2
    assert stats.tasks_failed == 0
    assert stats.tasks_cancelled == 0
    assert stats.scheduler_steps == 3
    assert stats.timers_scheduled == 0 and stats.timers_fired == 0
    assert stats.messages_sent == 0 and stats.messages_received == 0

    def second():
        yield loom.sleep(0.001)
        return 2

    assert rt.run(second, name="second") == 2
    assert rt.now_us == 1000
    assert rt.stats().tasks_submitted == 3
    assert rt.stats().scheduler_steps == 5
    assert len(rt.trace()) == 7
    assert rt.trace()[4].startswith("000000000 000005 task.start t3 second")
    assert rt.trace()[5].startswith("000001000 000006 timer.fire t3")
    assert rt.trace()[6].startswith("000001000 000007 task.finish t3 ok")


def test_channel_capacity_and_close_idempotent() -> None:
    """Channel exposes capacity/qsize/closed and close() is idempotent."""
    channel = loom.Channel(capacity=2)
    assert channel.capacity == 2
    assert channel.qsize == 0
    assert channel.id is None
    channel.close()
    channel.close()
    assert channel.closed

    def sender():
        yield channel.send(1)
        return "sent"

    rt = loom.Runtime()
    handle = rt.submit(sender, name="sender")
    rt.run_until_idle()
    assert handle.status is loom.TaskStatus.FAILED
    assert isinstance(handle.exception(), loom.ChannelClosed)
    assert str(handle.exception()) == "channel c1 closed"
    assert channel.id == 1
    assert rt.stats().messages_sent == 0
