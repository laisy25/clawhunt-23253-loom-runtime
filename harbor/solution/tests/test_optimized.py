"""Regression tests for the optimised LOOM runtime (reference solution).

These tests pin the semantics touched by the optimisation: timer ordering,
channel close/buffer behaviour, cancellation paths, structured scopes, joins,
deadlock detection and the canonical trace/stats contract.  They are written so
that each of the three injected semantic faults is caught.
"""

from __future__ import annotations

import hashlib

import pytest

import loom


def test_timer_tie_break_and_virtual_time() -> None:
    """Equal deadlines fire in scheduling order; virtual time advances to the deadline."""
    wake: list[str] = []

    def sleeper(label: str, delay: float):
        yield loom.sleep(delay)
        wake.append(label)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("timers")
        scope.submit(sleeper, "a", 0.01, name="a")
        scope.submit(sleeper, "b", 0.03, name="b")
        scope.submit(sleeper, "c", 0.01, name="c")
        scope.submit(sleeper, "d", 0.01, name="d")
        values = yield scope.join()
        return values, rt.now_us

    rt = loom.Runtime()
    values, now_us = rt.run(main, rt, name="main")
    assert values == ["a", "b", "c", "d"]
    assert wake == ["a", "c", "d", "b"], wake
    assert now_us == 30000
    fires = [line for line in rt.trace() if " timer.fire " in line]
    assert [line.split()[-1] for line in fires] == ["t2", "t4", "t5", "t3"], fires
    assert all(line.startswith("000010000 ") for line in fires[:3]), fires
    assert fires[3].startswith("000030000 ")


def test_scope_failure_cancels_pending_and_blocked_siblings() -> None:
    """A failing child cancels pending and blocked siblings and reports ScopeFailed."""
    side: list[str] = []

    def failing():
        raise ValueError("boom")
        yield  # pragma: no cover - makes the function a generator

    def sleeper(label: str):
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            side.append(label + "-cancelled")
            raise
        side.append(label + "-done")
        return label

    def pending(label: str):
        side.append(label + "-ran")
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("work")
        scope.submit(failing, name="failing")
        scope.submit(sleeper, "s1", name="s1")
        scope.submit(sleeper, "s2", name="s2")
        scope.submit(pending, "p1", name="p1")
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return exc.cancelled, exc.errors, exc.scope, scope.failed, scope.cancelled
        return "unexpected"

    rt = loom.Runtime()
    cancelled, errors, scope_name, failed, scope_cancelled = rt.run(main, rt, name="main")
    assert cancelled == 3
    assert [type(error).__name__ for error in errors] == ["ValueError"]
    assert scope_name == "work"
    assert failed is True and scope_cancelled is True
    assert side == [], side
    trace = rt.trace()
    assert any("scope.fail s1 t2" in line for line in trace), trace
    assert any("scope.cancel s1" in line for line in trace), trace
    assert sum(1 for line in trace if "task.cancel" in line) == 3
    assert sum(1 for line in trace if "timer.fire" in line) == 0
    assert rt.stats().tasks_cancelled == 3


def test_close_keeps_buffered_items_receivable() -> None:
    """close() leaves buffered items for later receivers, then raises ChannelClosed."""
    seen: list[object] = []

    def producer(channel: loom.Channel):
        yield channel.send("a")
        yield channel.send("b")
        channel.close()
        return "closed"

    def consumer(channel: loom.Channel):
        for _ in range(2):
            seen.append((yield channel.recv()))
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            seen.append(("closed", exc.channel))
            return "done"
        return "unexpected"

    def main(rt: loom.Runtime):
        channel = loom.Channel()
        scope = rt.create_scope("ch")
        scope.submit(producer, channel, name="producer")
        scope.submit(consumer, channel, name="consumer")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["closed", "done"]
    assert seen == ["a", "b", ("closed", 1)], seen
    assert rt.stats().messages_received == 2
    assert sum(1 for line in rt.trace() if " ch.recv " in line) == 2


def test_channel_waiter_fifo_and_backpressure() -> None:
    """Blocked receivers are served in blocking order; bounded senders wait FIFO."""
    received: list[int] = []
    channel = loom.Channel(capacity=2)

    def producer():
        for value in (1, 2, 3, 4, 5):
            yield channel.send(value)
        return "sent"

    def consumer():
        for _ in range(5):
            received.append((yield channel.recv()))
        return "done"

    def main(rt: loom.Runtime):
        scope = rt.create_scope("ch")
        scope.submit(producer, name="producer")
        scope.submit(consumer, name="consumer")
        return (yield scope.join())

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ["sent", "done"]
    assert received == [1, 2, 3, 4, 5]
    events = [line.split()[2:] for line in rt.trace() if " ch." in line]
    assert events == [
        ["ch.send", "t2", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
        ["ch.send", "t2", "c1"],
        ["ch.recv", "t3", "c1"],
    ], events


def test_cancel_pending_and_blocked_sleep() -> None:
    """Pending tasks never run; sleeping tasks are woken immediately when cancelled."""
    ran: list[str] = []

    def pending():
        ran.append("pending")
        return 1

    def sleeping():
        yield loom.sleep(0.05)
        return "slept"

    rt = loom.Runtime()
    pending_handle = rt.submit(pending, name="pending")
    sleep_handle = rt.submit(sleeping, name="sleeping")
    assert pending_handle.cancel() is True
    assert pending_handle.status is loom.TaskStatus.CANCELLED
    assert pending_handle.cancel() is False
    rt.run_until_idle()
    assert ran == []
    assert sleep_handle.status is loom.TaskStatus.SUCCEEDED

    rt2 = loom.Runtime()
    sleeper = rt2.submit(sleeping, name="sleeper")
    canceller = rt2.submit(cancel_after, sleeper)
    rt2.run_until_idle()
    assert sleeper.status is loom.TaskStatus.CANCELLED
    assert rt2.now_us == 1000
    assert canceller.status is loom.TaskStatus.SUCCEEDED
    assert not any("timer.fire t1" in line for line in rt2.trace())
    assert sum(1 for line in rt2.trace() if "timer.fire" in line) == 1


def cancel_after(handle: loom.TaskHandle):
    """Cancel ``handle`` after 1 ms and report whether the request was accepted."""
    yield loom.sleep(0.001)
    assert handle.cancel() is True
    return "cancelled"


def test_cancel_blocked_receiver_and_sender() -> None:
    """Cancelling blocked channel operations removes the waiter without losing items."""
    channel = loom.Channel()
    got: list[int] = []

    def receiver(label: str):
        item = yield channel.recv()
        got.append(item)
        return (label, item)

    def sender():
        yield loom.sleep(0.01)
        yield channel.send(7)
        return "sent"

    def main(rt: loom.Runtime):
        first = rt.submit(receiver, "first", name="first")
        second = rt.submit(receiver, "second", name="second")
        rt.submit(sender, name="sender")
        yield loom.sleep(0.001)
        assert first.cancel() is True
        yield loom.join(second)
        try:
            yield loom.join(first)
        except loom.Cancelled:
            pass
        return first.status.value, second.status.value, got

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ("cancelled", "succeeded", [7])
    assert got == [7]
    assert rt.stats().messages_received == 1

    full = loom.Channel(capacity=1)

    def blocked_sender(label: str, value: int):
        yield full.send(value)
        return (label, "sent")

    def main2(rt: loom.Runtime):
        first = rt.submit(blocked_sender, "first", 1, name="first")
        second = rt.submit(blocked_sender, "second", 2, name="second")
        yield loom.sleep(0.001)
        assert second.cancel() is True
        item = yield full.recv()
        yield loom.sleep(0)
        return first.status.value, second.status.value, item, full.qsize

    rt2 = loom.Runtime()
    assert rt2.run(main2, rt2, name="main") == ("succeeded", "cancelled", 1, 0)
    assert rt2.stats().messages_sent == 1


def test_cancel_self_and_caught_return() -> None:
    """Self-cancellation fires at the next checkpoint; swallowing it completes the task."""
    side: list[str] = []

    def self_cancel():
        assert loom.current_task().cancel() is True
        try:
            yield loom.check_cancelled()
        except loom.Cancelled:
            side.append("self")
            raise

    def swallower():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            side.append("swallow")
            return "swallowed"

    def main(rt: loom.Runtime):
        first = rt.submit(self_cancel, name="self")
        second = rt.submit(swallower, name="swallower")
        yield loom.sleep(0.001)
        second.cancel()
        yield loom.sleep(0.001)
        try:
            yield loom.join(first)
        except loom.Cancelled:
            pass
        return first.status.value, second.status.value, second.result()

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ("cancelled", "succeeded", "swallowed")
    assert sorted(side) == ["self", "swallow"], side
    assert rt.stats().tasks_cancelled == 1
    assert rt.stats().tasks_completed == 2


def test_owner_cancel_propagates_to_owned_scopes() -> None:
    """Cancelling a task cancels the scopes it owns and their children."""
    side: list[str] = []

    def grandchild():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            side.append("grandchild")
            raise

    def parent(rt: loom.Runtime):
        inner = rt.create_scope("inner")
        inner.submit(grandchild, name="grandchild")
        try:
            yield inner.join()
        except loom.Cancelled:
            side.append("parent")
            raise

    def main(rt: loom.Runtime):
        outer = rt.create_scope("outer")
        parent_handle = outer.submit(parent, rt, name="parent")
        yield loom.sleep(0.001)
        assert parent_handle.cancel() is True
        try:
            yield loom.join(parent_handle)
        except loom.Cancelled:
            pass
        try:
            yield outer.join()
        except loom.ScopeFailed as exc:
            return parent_handle.status.value, exc.cancelled, exc.errors

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == ("cancelled", 1, ())
    assert sorted(side) == ["grandchild", "parent"], side
    trace = rt.trace()
    assert any("scope.cancel s2" in line for line in trace), trace
    assert any("task.cancel t2" in line for line in trace), trace
    assert any("task.cancel t3" in line for line in trace), trace
    assert rt.stats().tasks_cancelled == 2


def test_owner_exit_cancels_children() -> None:
    """A task that returns without joining cancels its still-running scope children."""
    side: list[str] = []

    def child(label: str):
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            side.append(label + "-cancelled")
            raise
        side.append(label + "-done")

    def owner(rt: loom.Runtime):
        scope = rt.create_scope("orphan")
        scope.submit(child, "a", name="a")
        scope.submit(child, "b", name="b")
        yield loom.sleep(0.001)
        return "owner-done"

    def main(rt: loom.Runtime):
        handle = rt.submit(owner, rt, name="owner")
        yield loom.join(handle)
        return rt.stats().tasks_cancelled, rt.now_us

    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == (2, 1000)
    assert sorted(side) == ["a-cancelled", "b-cancelled"], side
    assert any("scope.cancel s1" in line for line in rt.trace())


def test_join_multiple_joiners_id_order_and_exceptions() -> None:
    """Joiners wake in task-id order; failed targets re-raise their exception."""
    order: list[str] = []

    def target():
        yield loom.sleep(0.01)
        return "value"

    def joiner(label: str, delay: float):
        yield loom.sleep(delay)
        value = yield loom.join(handle)
        order.append(label)
        return (label, value)

    def main(rt: loom.Runtime):
        nonlocal handle
        handle = rt.submit(target, name="target")
        scope = rt.create_scope("joiners")
        scope.submit(joiner, "j2", 0.001, name="j2")
        scope.submit(joiner, "j3", 0.0, name="j3")
        scope.submit(joiner, "j4", 0.002, name="j4")
        return (yield scope.join())

    handle = None
    rt = loom.Runtime()
    assert rt.run(main, rt, name="main") == [
        ("j2", "value"),
        ("j3", "value"),
        ("j4", "value"),
    ]
    assert order == ["j2", "j3", "j4"], order

    def bad():
        yield loom.check_cancelled()
        raise ValueError("boom")

    def main2(rt: loom.Runtime):
        handle = rt.submit(bad, name="bad")
        try:
            yield loom.join(handle)
        except ValueError as exc:
            return handle.status.value, str(exc), type(handle.exception()).__name__
        return "unexpected"

    rt2 = loom.Runtime()
    assert rt2.run(main2, rt2, name="main") == ("failed", "boom", "ValueError")


def test_deadlock_detection_and_recovery() -> None:
    """DeadlockError lists blocked tasks; cancelling them recovers the runtime."""
    channel = loom.Channel()
    handles: list[loom.TaskHandle] = []

    def blocked_recv():
        yield channel.recv()

    def blocked_join():
        yield loom.join(handles[0])

    rt = loom.Runtime()
    handles.append(rt.submit(blocked_recv, name="recv"))
    handles.append(rt.submit(blocked_join, name="join"))
    with pytest.raises(loom.DeadlockError) as info:
        rt.run_until_idle()
    assert info.value.pending == (1, 2)
    assert str(info.value) == "deadlock: 2 task(s) blocked: t1, t2"
    assert handles[1].cancel() is True
    with pytest.raises(loom.DeadlockError) as info2:
        rt.run_until_idle()
    assert info2.value.pending == (1,)
    assert handles[1].status is loom.TaskStatus.CANCELLED
    assert handles[0].cancel() is True
    rt.run_until_idle()
    assert handles[0].status is loom.TaskStatus.CANCELLED
    assert rt.stats().tasks_cancelled == 2


def test_trace_golden_and_stats() -> None:
    """The canonical trace and counters match the contract for a small scenario."""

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
    assert stats.scheduler_steps == 3
    assert stats.timers_scheduled == 0
    assert stats.messages_sent == 0


def test_runtime_reuse_and_channel_ids() -> None:
    """Runtimes are reusable; channel ids follow first use."""
    first = loom.Channel()
    second = loom.Channel()

    def user():
        yield first.send("a")
        yield second.send("b")
        yield first.recv()
        yield second.recv()
        return "ok"

    def second_run():
        yield loom.sleep(0.001)
        return 2

    rt = loom.Runtime()
    assert rt.run(user, name="main") == "ok"
    assert (first.id, second.id) == (1, 2)
    assert rt.run(second_run, name="second") == 2
    assert rt.now_us == 1000
    assert rt.stats().tasks_submitted == 2
    assert rt.stats().scheduler_steps == 3


def test_invalid_usage_errors() -> None:
    """Misuse raises the documented error types and messages."""
    rt = loom.Runtime()
    with pytest.raises(ValueError):
        loom.sleep(-0.1)
    with pytest.raises(ValueError):
        loom.Channel(-1)
    with pytest.raises(TypeError):
        loom.join("x")  # type: ignore[arg-type]

    def self_join():
        try:
            yield loom.join(loom.current_task())
        except loom.InvalidStateError as exc:
            return str(exc)
        return "unexpected"

    assert rt.run(self_join, name="self") == "join() cannot target the current task"
    handle = rt.submit(self_join, name="pending")
    with pytest.raises(loom.TaskNotDone):
        handle.result()
    rt.run_until_idle()
    assert handle.status is loom.TaskStatus.SUCCEEDED


def test_non_generator_and_unsupported_yield() -> None:
    """Non-generator bodies and unsupported yield values fail the task."""

    def plain():
        return 1

    def bad_yield():
        yield 42
        return 1

    rt = loom.Runtime()
    first = rt.submit(plain, name="plain")
    second = rt.submit(bad_yield, name="bad")
    rt.run_until_idle()
    assert first.status is loom.TaskStatus.FAILED
    assert str(first.exception()) == "task function must return a generator"
    assert second.status is loom.TaskStatus.FAILED
    assert "unsupported request: int" in str(second.exception())
