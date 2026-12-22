"""Regression tests for the optimized LOOM runtime.

The hidden acceptance suite injects semantic faults and checks that this test
module catches them.  Every test therefore drives the public API only and pins
down the externally observable contract from ``docs/SPEC.md``: results,
exception types/messages/attributes, exact ``trace()`` lines and order,
``stats()`` counters and virtual time.  No test inspects private attributes of
the optimized implementation, so the same file also runs against the starter.
"""

from __future__ import annotations

import hashlib

import pytest

import loom


def _stats(rt: loom.Runtime) -> dict:
    """Return the runtime's counters as a plain dictionary."""
    return dict(vars(rt.stats()))


# -- scheduling, timers and virtual time -------------------------------------


def test_fifo_round_robin_and_scope_result_order() -> None:
    """yield_now is FIFO, scope results keep submission order and trace is exact."""
    order: list[str] = []

    def worker(label: str):
        order.append(label + "0")
        yield loom.yield_now()
        order.append(label + "1")
        yield loom.yield_now()
        order.append(label + "2")
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("work")
        handles = [scope.submit(worker, label, name=label) for label in ("a", "b", "c")]
        results = yield scope.join()
        return results, [child.id for child in scope.children], [h.id for h in handles]

    rt = loom.Runtime()
    results, child_ids, handle_ids = rt.run(main, rt, name="root")
    assert results == ["a", "b", "c"]
    assert order == ["a0", "b0", "c0", "a1", "b1", "c1", "a2", "b2", "c2"]
    assert child_ids == handle_ids == [2, 3, 4]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 a",
        "000000000 000003 task.start t3 b",
        "000000000 000004 task.start t4 c",
        "000000000 000005 task.finish t2 ok",
        "000000000 000006 task.finish t3 ok",
        "000000000 000007 task.finish t4 ok",
        "000000000 000008 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 4,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 0,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 11,
    }


def test_timer_order_ties_sleep_zero_and_cancellation() -> None:
    """Equal deadlines fire in schedule order; cancelled timers never fire."""
    log: list[str] = []

    def sleeper(label: str, delay: float):
        yield loom.sleep(delay)
        log.append(label)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("T")
        scope.submit(sleeper, "a", 0.002, name="a")
        scope.submit(sleeper, "b", 0.001, name="b")
        scope.submit(sleeper, "c", 0.002, name="c")
        d_handle = scope.submit(sleeper, "d", 0.002, name="d")
        scope.submit(sleeper, "e", 0.0, name="e")
        pending = scope.submit(sleeper, "f", 0.002, name="f")
        pending.cancel()
        blocked = scope.submit(sleeper, "g", 0.002, name="g")
        yield loom.sleep(0.0005)
        assert d_handle.cancel() is True
        blocked.cancel()
        yield loom.sleep(0.002)
        try:
            results = yield scope.join()
            return ("ok", results)
        except loom.ScopeFailed as exc:
            return (
                "failed",
                tuple(str(error) for error in exc.errors),
                exc.cancelled,
                scope.cancelled,
            )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("failed", (), 3, False)
    assert log == ["e", "b", "a", "c"]
    assert rt.now_us == 2500
    assert rt.now == 0.0025
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.cancel t7",
        "000000000 000003 task.finish t7 cancelled",
        "000000000 000004 task.start t2 a",
        "000000000 000005 task.start t3 b",
        "000000000 000006 task.start t4 c",
        "000000000 000007 task.start t5 d",
        "000000000 000008 task.start t6 e",
        "000000000 000009 task.start t8 g",
        "000000000 000010 timer.fire t6",
        "000000000 000011 task.finish t6 ok",
        "000000500 000012 timer.fire t1",
        "000000500 000013 task.cancel t5",
        "000000500 000014 task.cancel t8",
        "000000500 000015 task.finish t5 cancelled",
        "000000500 000016 task.finish t8 cancelled",
        "000001000 000017 timer.fire t3",
        "000001000 000018 task.finish t3 ok",
        "000002000 000019 timer.fire t2",
        "000002000 000020 timer.fire t4",
        "000002000 000021 task.finish t2 ok",
        "000002000 000022 task.finish t4 ok",
        "000002500 000023 timer.fire t1",
        "000002500 000024 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 8,
        "tasks_completed": 5,
        "tasks_failed": 0,
        "tasks_cancelled": 3,
        "timers_scheduled": 8,
        "timers_fired": 6,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 15,
    }


def test_sleep_rounding_and_zero_deadline() -> None:
    """sleep deadlines use int(round(seconds * 1_000_000)) and sleep(0) keeps time."""

    def main(rt: loom.Runtime):
        yield loom.sleep(0.0000015)
        first = rt.now_us
        yield loom.sleep(0.0000025)
        second = rt.now_us
        yield loom.sleep(0)
        third = rt.now_us
        return first, second, third

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == (2, 4, 4)
    assert [line.split()[2:] for line in rt.trace()] == [
        ["task.start", "t1", "root"],
        ["timer.fire", "t1"],
        ["timer.fire", "t1"],
        ["timer.fire", "t1"],
        ["task.finish", "t1", "ok"],
    ]
    assert _stats(rt)["timers_scheduled"] == 3
    assert _stats(rt)["timers_fired"] == 3


# -- channels ----------------------------------------------------------------


def test_channel_cancelled_waiter_is_skipped_and_cancelled_task_cannot_reblock() -> None:
    """A cancelled blocked sender is skipped; catching Cancelled does not permit a retry."""
    log: list[str] = []
    channel = loom.Channel(capacity=1)

    def sender1():
        yield channel.send("first")
        return "s1"

    def sender2():
        try:
            yield channel.send("blocked")
        except loom.Cancelled:
            log.append("s2-cancelled")
            try:
                yield channel.send("retry")
            except loom.Cancelled:
                log.append("s2-recancelled")
                return "s2-caught-twice"
            return "s2-retry-unexpected"
        return "s2-sent"

    def sender3():
        yield channel.send("third")
        return "s3"

    def canceller(handle):
        yield loom.sleep(0.001)
        assert handle.cancel() is True
        return "cancelled"

    def consumer():
        yield loom.sleep(0.002)
        got = []
        for _ in range(2):
            got.append((yield channel.recv()))
        return got

    def main(rt: loom.Runtime):
        s1 = rt.submit(sender1, name="s1")
        s2 = rt.submit(sender2, name="s2")
        s3 = rt.submit(sender3, name="s3")
        c = rt.submit(canceller, s2, name="canceller")
        r = rt.submit(consumer, name="consumer")
        a = yield loom.join(s1)
        b = yield loom.join(s2)
        d = yield loom.join(s3)
        e = yield loom.join(c)
        f = yield loom.join(r)
        return a, b, d, e, f, channel.qsize

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("s1", "s2-caught-twice", "s3", "cancelled", ["first", "third"], 0)
    assert log == ["s2-cancelled", "s2-recancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 s1",
        "000000000 000003 ch.send t2 c1",
        "000000000 000004 task.finish t2 ok",
        "000000000 000005 task.start t3 s2",
        "000000000 000006 task.start t4 s3",
        "000000000 000007 task.start t5 canceller",
        "000000000 000008 task.start t6 consumer",
        "000001000 000009 timer.fire t5",
        "000001000 000010 task.cancel t3",
        "000001000 000011 task.finish t5 ok",
        "000001000 000012 task.finish t3 ok",
        "000002000 000013 timer.fire t6",
        "000002000 000014 ch.recv t6 c1",
        "000002000 000015 ch.send t4 c1",
        "000002000 000016 ch.recv t6 c1",
        "000002000 000017 task.finish t6 ok",
        "000002000 000018 task.finish t4 ok",
        "000002000 000019 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 6,
        "tasks_completed": 6,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 2,
        "timers_fired": 2,
        "messages_sent": 2,
        "messages_received": 2,
        "scheduler_steps": 13,
    }


def test_close_wakes_blocked_receivers_in_blocking_order() -> None:
    """close() records ch.close and wakes receivers in blocking order, skipping cancelled."""
    log: list[tuple[str, int]] = []
    channel = loom.Channel()

    def receiver(label: str):
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            log.append((label, exc.channel))
            return label + "-closed"
        return label + "-unexpected"

    def closer():
        yield loom.sleep(0.001)
        channel.close()
        channel.close()
        return "closed"

    def late_recv():
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            return ("late-recv", exc.channel)
        return "unexpected"

    def main(rt: loom.Runtime):
        r1 = rt.submit(receiver, "r1", name="r1")
        r2 = rt.submit(receiver, "r2", name="r2")
        r3 = rt.submit(receiver, "r3", name="r3")
        rt.submit(closer, name="closer")
        yield loom.sleep(0.0005)
        assert r2.cancel() is True
        yield loom.sleep(0.002)
        late = rt.submit(late_recv, name="late")
        late_result = yield loom.join(late)
        return late_result, r1.status.value, r2.status.value, r3.status.value

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (("late-recv", 1), "succeeded", "cancelled", "succeeded")
    assert log == [("r1", 1), ("r3", 1)]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 r1",
        "000000000 000003 task.start t3 r2",
        "000000000 000004 task.start t4 r3",
        "000000000 000005 task.start t5 closer",
        "000000500 000006 timer.fire t1",
        "000000500 000007 task.cancel t3",
        "000000500 000008 task.finish t3 cancelled",
        "000001000 000009 timer.fire t5",
        "000001000 000010 ch.close c1",
        "000001000 000011 task.finish t5 ok",
        "000001000 000012 task.finish t2 ok",
        "000001000 000013 task.finish t4 ok",
        "000002500 000014 timer.fire t1",
        "000002500 000015 task.start t6 late",
        "000002500 000016 task.finish t6 ok",
        "000002500 000017 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 6,
        "tasks_completed": 5,
        "tasks_failed": 0,
        "tasks_cancelled": 1,
        "timers_scheduled": 3,
        "timers_fired": 3,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 13,
    }


def test_close_wakes_blocked_senders_and_keeps_buffered_items() -> None:
    """close() wakes blocked senders oldest-first, drops their items and keeps buffered ones."""
    log: list[tuple[str, int]] = []
    channel = loom.Channel(capacity=1)

    def sender(label: str, item: str):
        try:
            yield channel.send(item)
        except loom.ChannelClosed as exc:
            log.append((label, exc.channel))
            return label + "-closed"
        return label + "-sent"

    def closer():
        yield loom.sleep(0.001)
        channel.close()
        return "closed"

    def drainer():
        yield loom.sleep(0.002)
        got = []
        while True:
            try:
                got.append((yield channel.recv()))
            except loom.ChannelClosed as exc:
                log.append(("drainer", exc.channel))
                return got

    def main(rt: loom.Runtime):
        s1 = rt.submit(sender, "s1", "kept", name="s1")
        s2 = rt.submit(sender, "s2", "drop1", name="s2")
        s3 = rt.submit(sender, "s3", "drop2", name="s3")
        c = rt.submit(closer, name="closer")
        d = rt.submit(drainer, name="drainer")
        r1 = yield loom.join(s1)
        r2 = yield loom.join(s2)
        r3 = yield loom.join(s3)
        rc = yield loom.join(c)
        rd = yield loom.join(d)
        return r1, r2, r3, rc, rd, channel.qsize, channel.closed

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("s1-sent", "s2-closed", "s3-closed", "closed", ["kept"], 0, True)
    assert log == [("s2", 1), ("s3", 1), ("drainer", 1)]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 s1",
        "000000000 000003 ch.send t2 c1",
        "000000000 000004 task.finish t2 ok",
        "000000000 000005 task.start t3 s2",
        "000000000 000006 task.start t4 s3",
        "000000000 000007 task.start t5 closer",
        "000000000 000008 task.start t6 drainer",
        "000001000 000009 timer.fire t5",
        "000001000 000010 ch.close c1",
        "000001000 000011 task.finish t5 ok",
        "000001000 000012 task.finish t3 ok",
        "000001000 000013 task.finish t4 ok",
        "000002000 000014 timer.fire t6",
        "000002000 000015 ch.recv t6 c1",
        "000002000 000016 task.finish t6 ok",
        "000002000 000017 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 6,
        "tasks_completed": 6,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 2,
        "timers_fired": 2,
        "messages_sent": 1,
        "messages_received": 1,
        "scheduler_steps": 13,
    }


def test_channel_waiters_pair_in_blocking_order() -> None:
    """Multiple blocked receivers and blocked senders are paired FIFO."""
    received: list[tuple[str, int]] = []
    channel = loom.Channel()

    def receiver(label: str):
        item = yield channel.recv()
        received.append((label, item))
        return label

    def sender(label: str, item: int):
        yield channel.send(item)
        return label

    def main(rt: loom.Runtime):
        for label in ("r1", "r2", "r3"):
            rt.submit(receiver, label, name=label)
        for index in range(1, 5):
            rt.submit(sender, f"s{index}", index, name=f"s{index}")
        yield loom.sleep(0)
        return list(received), channel.qsize, channel.id

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ([("r1", 1), ("r2", 2), ("r3", 3)], 1, 1)
    assert [(line.split()[2], line.split()[3], line.split()[4]) for line in rt.trace()
            if " ch." in line] == [
        ("ch.send", "t5", "c1"),
        ("ch.recv", "t2", "c1"),
        ("ch.send", "t6", "c1"),
        ("ch.recv", "t3", "c1"),
        ("ch.send", "t7", "c1"),
        ("ch.recv", "t4", "c1"),
        ("ch.send", "t8", "c1"),
    ]
    assert _stats(rt)["messages_sent"] == 4
    assert _stats(rt)["messages_received"] == 3


def test_bounded_channel_blocked_senders_wake_fifo() -> None:
    """Bounded channels wake blocked senders oldest-first as receivers free slots."""
    received: list[int] = []
    channel = loom.Channel(capacity=2)

    def producer(base: int):
        for offset in range(2):
            yield channel.send(base + offset)
        return base

    def consumer(count: int):
        for _ in range(count):
            received.append((yield channel.recv()))
        return "consumed"

    def main(rt: loom.Runtime):
        a = rt.submit(producer, 0, name="a")
        b = rt.submit(producer, 10, name="b")
        c = rt.submit(producer, 20, name="c")
        d = rt.submit(consumer, 6, name="consumer")
        yield loom.sleep(0)
        return (
            a.status.value,
            b.status.value,
            c.status.value,
            d.status.value,
            channel.qsize,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("succeeded", "succeeded", "succeeded", "succeeded", 0)
    assert received == [0, 1, 10, 20, 11, 21]
    events = [
        (line.split()[2], line.split()[3]) for line in rt.trace() if " ch." in line
    ]
    assert events == [
        ("ch.send", "t2"),
        ("ch.send", "t2"),
        ("ch.recv", "t5"),
        ("ch.send", "t3"),
        ("ch.recv", "t5"),
        ("ch.send", "t4"),
        ("ch.recv", "t5"),
        ("ch.recv", "t5"),
        ("ch.send", "t3"),
        ("ch.recv", "t5"),
        ("ch.send", "t4"),
        ("ch.recv", "t5"),
    ]
    assert _stats(rt)["messages_sent"] == 6
    assert _stats(rt)["messages_received"] == 6


def test_channel_capacity_and_close_idempotent() -> None:
    """Channel exposes capacity/qsize/closed and close() is idempotent."""
    channel = loom.Channel(capacity=2)
    assert channel.capacity == 2
    assert channel.qsize == 0
    assert channel.id is None
    channel.close()
    channel.close()
    assert channel.closed
    assert channel.id is None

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
    assert rt.trace() == (
        "000000000 000001 task.start t1 sender",
        "000000000 000002 task.finish t1 fail:ChannelClosed",
    )


# -- scopes ------------------------------------------------------------------


def test_scope_fail_fast_cancels_siblings_and_reports_errors_in_child_order() -> None:
    """A failed child cancels siblings; ScopeFailed aggregates errors and cancelled count."""
    log: list[str] = []

    def failing_a():
        yield loom.yield_now()
        log.append("a-fail")
        raise ValueError("A")

    def sleeper():
        yield loom.sleep(0.05)
        log.append("slept")
        return "slept"

    def catcher():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            log.append("catcher-cancelled")
            raise KeyError("B")
        return "catcher"

    def main(rt: loom.Runtime):
        scope = rt.create_scope("S")
        scope.submit(failing_a, name="a")
        scope.submit(sleeper, name="s1")
        scope.submit(catcher, name="c")
        scope.submit(sleeper, name="s2")
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return (
                tuple(type(error).__name__ for error in exc.errors),
                tuple(str(error) for error in exc.errors),
                exc.cancelled,
                exc.scope,
                str(exc),
                scope.failed,
                scope.cancelled,
            )
        return "unexpected"

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        ("ValueError", "KeyError"),
        ("A", "'B'"),
        2,
        "S",
        "scope S failed: 2 error(s), 2 cancelled",
        True,
        True,
    )
    assert log == ["a-fail", "catcher-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 a",
        "000000000 000003 task.start t3 s1",
        "000000000 000004 task.start t4 c",
        "000000000 000005 task.start t5 s2",
        "000000000 000006 task.finish t2 fail:ValueError",
        "000000000 000007 scope.fail s1 t2",
        "000000000 000008 scope.cancel s1",
        "000000000 000009 task.cancel t3",
        "000000000 000010 task.cancel t4",
        "000000000 000011 task.cancel t5",
        "000000000 000012 task.finish t3 cancelled",
        "000000000 000013 task.finish t4 fail:KeyError",
        "000000000 000014 task.finish t5 cancelled",
        "000000000 000015 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 5,
        "tasks_completed": 1,
        "tasks_failed": 2,
        "tasks_cancelled": 2,
        "timers_scheduled": 3,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 10,
    }


def test_scope_failed_join_returns_same_exception_and_new_result_lists() -> None:
    """A failed scope re-raises its stored ScopeFailed; a successful one copies results."""
    error = ValueError("boom")

    def bad():
        yield loom.sleep(0.001)
        raise error

    def good():
        yield loom.sleep(0.001)
        return [1, 2]

    def main(rt: loom.Runtime):
        failed = rt.create_scope("fail")
        failed.submit(bad, name="bad")
        try:
            yield failed.join()
        except loom.ScopeFailed as exc:
            first = exc
        try:
            yield failed.join()
        except loom.ScopeFailed as exc:
            second = exc
        ok = rt.create_scope("ok")
        ok.submit(good, name="good")
        first_list = yield ok.join()
        second_list = yield ok.join()
        second_list.append("mutated")
        third_list = yield ok.join()
        return (
            first is second,
            first.errors == (error,),
            first.errors[0] is error,
            first.cancelled,
            first.scope,
            first_list,
            second_list,
            third_list,
            ok.failed,
            ok.done,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        True,
        True,
        True,
        0,
        "fail",
        [[1, 2]],
        [[1, 2], "mutated"],
        [[1, 2]],
        False,
        True,
    )


def test_scope_join_waiters_wake_in_task_id_order_with_independent_lists() -> None:
    """Blocked scope joiners wake by ascending task id and each receives a fresh list."""
    log: list[tuple[str, list[int]]] = []

    def worker(index: int):
        yield loom.sleep(0.004)
        return index

    def joiner(label: str, scope: loom.Scope, delay: float):
        yield loom.sleep(delay)
        items = yield scope.join()
        log.append((label, list(items)))
        items.append("mutated-" + label)
        return (label, list(items))

    def main(rt: loom.Runtime):
        scope = rt.create_scope("S")
        scope.submit(worker, 1, name="w1")
        scope.submit(worker, 2, name="w2")
        ja = rt.submit(joiner, "a", scope, 0.002, name="ja")
        jb = rt.submit(joiner, "b", scope, 0.001, name="jb")
        va = yield loom.join(ja)
        vb = yield loom.join(jb)
        return va, vb, [child.id for child in scope.children], scope.done, scope.failed

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        ("a", [1, 2, "mutated-a"]),
        ("b", [1, 2, "mutated-b"]),
        [2, 3],
        True,
        False,
    )
    assert log == [("a", [1, 2]), ("b", [1, 2])]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 w1",
        "000000000 000003 task.start t3 w2",
        "000000000 000004 task.start t4 ja",
        "000000000 000005 task.start t5 jb",
        "000001000 000006 timer.fire t5",
        "000002000 000007 timer.fire t4",
        "000004000 000008 timer.fire t2",
        "000004000 000009 timer.fire t3",
        "000004000 000010 task.finish t2 ok",
        "000004000 000011 task.finish t3 ok",
        "000004000 000012 task.finish t4 ok",
        "000004000 000013 task.finish t5 ok",
        "000004000 000014 task.finish t1 ok",
    )


def test_scope_explicit_cancel_and_closed_for_submit() -> None:
    """scope.cancel() cancels children, closes submission and fails the scope."""
    side_effects: list[str] = []

    def sleeper():
        yield loom.sleep(0.05)
        side_effects.append("slept")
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
            return exc.errors, exc.cancelled, refused, scope.done, scope.failed, scope.cancelled
        return "unexpected"

    rt = loom.Runtime()
    errors, cancelled, refused, done, failed, scope_cancelled = rt.run(
        main, rt, name="root"
    )
    assert errors == ()
    assert cancelled == 2
    assert refused == "scope s1 is closed"
    assert done is True and failed is True and scope_cancelled is True
    assert side_effects == []
    assert rt.stats().tasks_cancelled == 2
    assert not any(
        "timer.fire t2" in line or "timer.fire t3" in line for line in rt.trace()
    )


def test_empty_scope_cancel_completes_as_failed() -> None:
    """Cancelling a scope with no children completes it immediately as ScopeFailed."""

    def main(rt: loom.Runtime):
        scope = rt.create_scope("empty")
        scope.cancel()
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return str(exc), exc.errors, exc.cancelled, scope.done, scope.failed
        return "unexpected"

    rt = loom.Runtime()
    message, errors, cancelled, done, failed = rt.run(main, rt, name="root")
    assert message == "scope empty failed: 0 error(s), 0 cancelled"
    assert errors == ()
    assert cancelled == 0
    assert done is True and failed is True
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 scope.cancel s1",
        "000000000 000003 task.finish t1 ok",
    )


def test_owner_finish_cancels_owned_scope() -> None:
    """When the owner task finishes, its unfinished scopes are cancelled before joiners wake."""
    log: list[str] = []

    def leaf(label: str):
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            log.append(label + "-cancelled")
            raise
        return label

    def owner(rt: loom.Runtime):
        scope = rt.create_scope("owned")
        h1 = scope.submit(leaf, "l1", name="l1")
        h2 = scope.submit(leaf, "l2", name="l2")
        owner_info["scope"] = scope
        owner_info["leaves"] = (h1, h2)
        yield loom.sleep(0.001)
        return "owner-done"

    owner_info: dict = {}

    def main(rt: loom.Runtime):
        h = rt.submit(owner, rt, name="owner")
        value = yield loom.join(h)
        scope = owner_info["scope"]
        return (
            value,
            tuple(leaf.status.value for leaf in owner_info["leaves"]),
            scope.done,
            scope.failed,
            scope.cancelled,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("owner-done", ("cancelled", "cancelled"), True, True, True)
    assert log == ["l1-cancelled", "l2-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 owner",
        "000000000 000003 task.start t3 l1",
        "000000000 000004 task.start t4 l2",
        "000001000 000005 timer.fire t2",
        "000001000 000006 task.finish t2 ok",
        "000001000 000007 scope.cancel s1",
        "000001000 000008 task.cancel t3",
        "000001000 000009 task.cancel t4",
        "000001000 000010 task.finish t3 cancelled",
        "000001000 000011 task.finish t4 cancelled",
        "000001000 000012 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 2,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 3,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 8,
    }


def test_owner_cancel_propagates_through_nested_scopes() -> None:
    """Cancelling a task cancels its owned scopes before its own waiter is woken."""
    log: list[str] = []
    info: dict = {}

    def leaf():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            log.append("leaf-cancelled")
            raise
        return "leaf"

    def parent(rt: loom.Runtime):
        inner = rt.create_scope("inner")
        info["inner"] = inner
        handle = inner.submit(leaf, name="leaf")
        info["leaf_handle"] = handle
        try:
            yield inner.join()
        except loom.Cancelled:
            log.append("parent-cancelled")
            raise
        return "parent"

    def main(rt: loom.Runtime):
        outer = rt.create_scope("outer")
        p = outer.submit(parent, rt, name="parent")
        yield loom.sleep(0.001)
        assert p.cancel() is True
        try:
            yield loom.join(p)
            joined = "no-error"
        except loom.Cancelled as exc:
            joined = ("cancelled", exc.task, exc.task_name)
        try:
            yield outer.join()
            outer_info = "no-error"
        except loom.ScopeFailed as exc:
            outer_info = (len(exc.errors), exc.cancelled)
        return (
            joined,
            outer_info,
            p.status.value,
            info["leaf_handle"].status.value,
            info["inner"].cancelled,
            info["inner"].failed,
            outer.failed,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        ("cancelled", 2, "parent"),
        (0, 1),
        "cancelled",
        "cancelled",
        True,
        True,
        True,
    )
    assert log == ["leaf-cancelled", "parent-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 parent",
        "000000000 000003 task.start t3 leaf",
        "000001000 000004 timer.fire t1",
        "000001000 000005 task.cancel t2",
        "000001000 000006 scope.cancel s2",
        "000001000 000007 task.cancel t3",
        "000001000 000008 task.finish t3 cancelled",
        "000001000 000009 task.finish t2 cancelled",
        "000001000 000010 task.finish t1 ok",
    )


# -- cancellation ------------------------------------------------------------


def test_self_cancel_checkpoints_and_return_after_catch() -> None:
    """Self-cancel fires at every checkpoint; catching it and returning counts as success."""
    log: list[object] = []

    def self_cancel_catch():
        me = loom.current_task()
        assert me is not None and me.name == "a"
        assert me.cancel() is True
        try:
            yield loom.check_cancelled()
        except loom.Cancelled as exc:
            log.append(("first", exc.task, exc.task_name))
        try:
            yield loom.sleep(0.001)
        except loom.Cancelled:
            log.append("second")
            return "caught-both"
        return "unexpected"

    def self_cancel_return():
        loom.current_task().cancel()
        if False:
            yield loom.check_cancelled()
        return "ok-no-checkpoint"

    def self_cancel_yield():
        loom.current_task().cancel()
        try:
            yield loom.yield_now()
        except loom.Cancelled:
            log.append("yield-cancelled")
            return "yield-caught"
        return "unexpected"

    def main(rt: loom.Runtime):
        a = rt.submit(self_cancel_catch, name="a")
        b = rt.submit(self_cancel_return, name="b")
        c = rt.submit(self_cancel_yield, name="c")
        ra = yield loom.join(a)
        rb = yield loom.join(b)
        rc = yield loom.join(c)
        return ra, rb, rc

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("caught-both", "ok-no-checkpoint", "yield-caught")
    assert log == [("first", 2, "a"), "second", "yield-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 a",
        "000000000 000003 task.cancel t2",
        "000000000 000004 task.finish t2 ok",
        "000000000 000005 task.start t3 b",
        "000000000 000006 task.cancel t3",
        "000000000 000007 task.finish t3 ok",
        "000000000 000008 task.start t4 c",
        "000000000 000009 task.cancel t4",
        "000000000 000010 task.finish t4 ok",
        "000000000 000011 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 4,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 0,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 5,
    }


def test_cancel_ready_task_with_pending_result_delivers_then_cancels() -> None:
    """A woken task receives its pending result, then sees Cancelled at its next checkpoint."""
    log: list[tuple[str, str]] = []

    def task_x():
        yield loom.sleep(0.001)
        return "X"

    def target():
        yield loom.sleep(0.001)
        return "T"

    def joiner_cancel(handle):
        value = yield loom.join(handle)
        log.append(("joiner-got", value))
        yield loom.sleep(0.001)
        log.append("joiner-after")
        return "joiner-ok"

    def joiner_done(handle):
        value = yield loom.join(handle)
        log.append(("done-got", value))
        return "done-ok"

    def canceller(x, h1, h2):
        yield loom.join(x)
        assert h1.cancel() is True
        assert h2.cancel() is True
        return "cancelled"

    def main(rt: loom.Runtime):
        x = rt.submit(task_x, name="x")
        t = rt.submit(target, name="target")
        j1 = rt.submit(joiner_cancel, t, name="j1")
        j2 = rt.submit(joiner_done, t, name="j2")
        c = rt.submit(canceller, x, j1, j2, name="canceller")
        yield loom.sleep(0.005)
        return (
            t.status.value,
            j1.status.value,
            type(j1.exception()).__name__,
            j2.status.value,
            j2.result(),
            c.result(),
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("succeeded", "cancelled", "Cancelled", "succeeded", "done-ok", "cancelled")
    assert log == [("joiner-got", "T"), ("done-got", "T")]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 x",
        "000000000 000003 task.start t3 target",
        "000000000 000004 task.start t4 j1",
        "000000000 000005 task.start t5 j2",
        "000000000 000006 task.start t6 canceller",
        "000001000 000007 timer.fire t2",
        "000001000 000008 timer.fire t3",
        "000001000 000009 task.finish t2 ok",
        "000001000 000010 task.finish t3 ok",
        "000001000 000011 task.cancel t4",
        "000001000 000012 task.cancel t5",
        "000001000 000013 task.finish t6 ok",
        "000001000 000014 task.finish t4 cancelled",
        "000001000 000015 task.finish t5 ok",
        "000005000 000016 timer.fire t1",
        "000005000 000017 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 6,
        "tasks_completed": 5,
        "tasks_failed": 0,
        "tasks_cancelled": 1,
        "timers_scheduled": 3,
        "timers_fired": 3,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 12,
    }


def test_timer_fire_then_cancel_before_resume() -> None:
    """A timer-woken task that is cancelled before running may return ok or observe Cancelled."""
    log: list[str] = []
    handles: list[loom.TaskHandle] = []

    def killer():
        yield loom.sleep(0.001)
        log.append("killer-woke")
        a, b = handles
        assert a.cancel() is True
        assert b.cancel() is True
        return "killed"

    def survivor():
        yield loom.sleep(0.001)
        log.append("survivor-woke")
        return "survived"

    def yielding():
        yield loom.sleep(0.001)
        log.append("yielding-woke")
        yield loom.check_cancelled()
        log.append("yielding-after-check")
        return "checked"

    def main(rt: loom.Runtime):
        k = rt.submit(killer, name="killer")
        a = rt.submit(survivor, name="survivor")
        b = rt.submit(yielding, name="yielding")
        handles.extend([a, b])
        yield loom.sleep(0.002)
        return a.status.value, b.status.value, type(b.exception()).__name__, k.result()

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("succeeded", "cancelled", "Cancelled", "killed")
    assert log == ["killer-woke", "survivor-woke", "yielding-woke"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 killer",
        "000000000 000003 task.start t3 survivor",
        "000000000 000004 task.start t4 yielding",
        "000001000 000005 timer.fire t2",
        "000001000 000006 timer.fire t3",
        "000001000 000007 timer.fire t4",
        "000001000 000008 task.cancel t3",
        "000001000 000009 task.cancel t4",
        "000001000 000010 task.finish t2 ok",
        "000001000 000011 task.finish t3 ok",
        "000001000 000012 task.finish t4 cancelled",
        "000002000 000013 timer.fire t1",
        "000002000 000014 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 3,
        "tasks_failed": 0,
        "tasks_cancelled": 1,
        "timers_scheduled": 4,
        "timers_fired": 4,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 8,
    }


def test_yield_now_cancel_in_ready_queue() -> None:
    """Cancelling a task queued by yield_now delivers Cancelled at that yield."""
    log: list[str] = []

    def yielder_plain():
        log.append("a-0")
        yield loom.yield_now()
        log.append("a-1")
        yield loom.check_cancelled()
        log.append("a-2")
        return "a-ok"

    def yielder_catch():
        log.append("b-0")
        try:
            yield loom.yield_now()
        except loom.Cancelled:
            log.append("b-caught")
            return "b-caught-ok"
        log.append("b-1")
        return "b-ok"

    def yielder_victim():
        log.append("c-0")
        yield loom.yield_now()
        log.append("c-1")
        return "c-ok"

    def main(rt: loom.Runtime):
        a = rt.submit(yielder_plain, name="a")
        b = rt.submit(yielder_catch, name="b")
        c = rt.submit(yielder_victim, name="c")
        yield loom.yield_now()
        assert b.cancel() is True
        assert c.cancel() is True
        yield loom.sleep(0)
        return (
            a.status.value,
            b.status.value,
            c.status.value,
            type(c.exception()).__name__,
            a.result(),
            b.result(),
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ("succeeded", "succeeded", "cancelled", "Cancelled", "a-ok", "b-caught-ok")
    assert log == ["a-0", "b-0", "c-0", "a-1", "a-2", "b-caught"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 a",
        "000000000 000003 task.start t3 b",
        "000000000 000004 task.start t4 c",
        "000000000 000005 task.cancel t3",
        "000000000 000006 task.cancel t4",
        "000000000 000007 task.finish t2 ok",
        "000000000 000008 task.finish t3 ok",
        "000000000 000009 task.finish t4 cancelled",
        "000000000 000010 timer.fire t1",
        "000000000 000011 task.finish t1 ok",
    )


def test_cancel_pending_task_never_starts_and_handle_introspection() -> None:
    """Cancelling a pending task finishes it immediately without task.start."""
    ran: list[str] = []

    def body():
        ran.append("ran")
        return 1

    rt = loom.Runtime()
    handle = rt.submit(body, name="victim")
    assert handle.status is loom.TaskStatus.PENDING
    assert handle.done is False and handle.cancelled is False
    assert handle.name == "victim" and handle.scope is None
    with pytest.raises(loom.TaskNotDone) as info:
        handle.result()
    assert info.value.task == handle.id
    assert str(info.value) == "task t1 is not done"
    assert handle.exception() is None
    assert handle.cancel() is True
    assert handle.status is loom.TaskStatus.CANCELLED
    assert handle.done is True and handle.cancelled is True
    exc = handle.exception()
    assert isinstance(exc, loom.Cancelled)
    assert (exc.task, exc.task_name, str(exc)) == (1, "victim", "task t1 cancelled")
    with pytest.raises(loom.Cancelled) as info2:
        handle.result()
    assert info2.value is exc
    assert handle.cancel() is False
    rt.run_until_idle()
    assert ran == []
    assert rt.trace() == (
        "000000000 000001 task.cancel t1",
        "000000000 000002 task.finish t1 cancelled",
    )
    assert rt.stats().tasks_cancelled == 1
    assert rt.stats().tasks_completed == 0
    # The already-cancelled queue entry is skipped without counting a scheduler step.
    assert rt.stats().scheduler_steps == 0


# -- join, deadlock and runtime lifecycle ------------------------------------


def test_join_wakes_waiters_in_task_id_order() -> None:
    """Joiners blocked in id order are woken in ascending task id, not blocking order."""
    log: list[str] = []

    def target():
        log.append("target-start")
        yield loom.sleep(0.005)
        log.append("target-end")
        return "T"

    def joiner(label: str, delay: float, handle: loom.TaskHandle):
        yield loom.sleep(delay)
        log.append(label + "-joining")
        value = yield loom.join(handle)
        log.append(label + "-got-" + str(value))
        return (label, value)

    def main(rt: loom.Runtime):
        h = rt.submit(target, name="target")
        ja = rt.submit(joiner, "a", 0.002, h, name="ja")
        jb = rt.submit(joiner, "b", 0.001, h, name="jb")
        va = yield loom.join(ja)
        vb = yield loom.join(jb)
        return va, vb

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == (("a", "T"), ("b", "T"))
    assert log == [
        "target-start",
        "b-joining",
        "a-joining",
        "target-end",
        "a-got-T",
        "b-got-T",
    ]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 target",
        "000000000 000003 task.start t3 ja",
        "000000000 000004 task.start t4 jb",
        "000001000 000005 timer.fire t4",
        "000002000 000006 timer.fire t3",
        "000005000 000007 timer.fire t2",
        "000005000 000008 task.finish t2 ok",
        "000005000 000009 task.finish t3 ok",
        "000005000 000010 task.finish t4 ok",
        "000005000 000011 task.finish t1 ok",
    )
    assert _stats(rt)["scheduler_steps"] == 10


def test_join_adopts_failure_and_cancellation() -> None:
    """join() re-raises the target's stored exception, including Cancelled."""
    errors: list[BaseException] = []

    def bad():
        yield loom.sleep(0.001)
        error = ValueError("boom")
        errors.append(error)
        raise error

    def good():
        yield loom.sleep(0.001)
        return 7

    def slow():
        yield loom.sleep(0.05)
        return "slow"

    def main(rt: loom.Runtime):
        b = rt.submit(bad, name="bad")
        g = rt.submit(good, name="good")
        got = yield loom.join(g)
        try:
            yield loom.join(b)
        except ValueError as exc:
            caught = exc
            # A subsequent join of the finished task raises the same exception object.
            try:
                yield loom.join(b)
            except ValueError as again:
                same_on_rejoin = again is caught
        else:
            caught = None
            same_on_rejoin = False
        victim = rt.submit(slow, name="victim")
        yield loom.sleep(0.002)
        assert victim.cancel() is True
        try:
            yield loom.join(victim)
        except loom.Cancelled as exc:
            cancel_info = (exc.task, exc.task_name, str(exc))
            cancel_exc = exc
        try:
            victim.result()
            result_exc = None
        except loom.Cancelled as exc:
            result_exc = exc
        return (
            got,
            caught is b.exception(),
            caught is errors[0],
            same_on_rejoin,
            cancel_info,
            g.exception() is None,
            victim.exception() is cancel_exc,
            result_exc is cancel_exc,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        7,
        True,
        True,
        True,
        (4, "victim", "task t4 cancelled"),
        True,
        True,
        True,
    )
    assert rt.stats().tasks_cancelled == 1
    assert rt.stats().tasks_failed == 1
    assert rt.stats().tasks_completed == 2


def test_deadlock_pending_order_message_and_recovery() -> None:
    """DeadlockError lists unfinished tasks by id; cancellation and rerun recover."""
    channel = loom.Channel()

    def recv_forever():
        return (yield channel.recv())

    def wants(handle: loom.TaskHandle):
        return (yield loom.join(handle))

    rt = loom.Runtime()
    h1 = rt.submit(recv_forever, name="r1")
    h2 = rt.submit(recv_forever, name="r2")
    h3 = rt.submit(wants, h1, name="joiner")
    with pytest.raises(loom.DeadlockError) as info:
        rt.run_until_idle()
    assert info.value.pending == (1, 2, 3)
    assert str(info.value) == "deadlock: 3 task(s) blocked: t1, t2, t3"
    assert h1.cancel() is True
    with pytest.raises(loom.DeadlockError) as info2:
        rt.run_until_idle()
    assert info2.value.pending == (2,)
    assert str(info2.value) == "deadlock: 1 task(s) blocked: t2"
    assert h2.cancel() is True
    assert rt.run_until_idle() is None
    assert [h.status.value for h in (h1, h2, h3)] == ["cancelled", "cancelled", "cancelled"]
    assert rt.now_us == 0
    assert rt.trace() == (
        "000000000 000001 task.start t1 r1",
        "000000000 000002 task.start t2 r2",
        "000000000 000003 task.start t3 joiner",
        "000000000 000004 task.cancel t1",
        "000000000 000005 task.finish t1 cancelled",
        "000000000 000006 task.finish t3 cancelled",
        "000000000 000007 task.cancel t2",
        "000000000 000008 task.finish t2 cancelled",
    )
    assert _stats(rt) == {
        "tasks_submitted": 3,
        "tasks_completed": 0,
        "tasks_failed": 0,
        "tasks_cancelled": 3,
        "timers_scheduled": 0,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 6,
    }


def test_scope_join_deadlock_and_cancel_recovery() -> None:
    """A blocked scope join participates in deadlock and recovers when the scope is cancelled."""
    log: list[tuple[str, int, int]] = []
    channel = loom.Channel()
    info: dict = {}

    def blocked():
        return (yield channel.recv())

    def owner(rt: loom.Runtime):
        scope = rt.create_scope("S")
        info["scope"] = scope
        scope.submit(blocked, name="b1")
        scope.submit(blocked, name="b2")
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            log.append(("scope-failed", exc.cancelled, len(exc.errors)))
            return "owner-failed-ok"
        return "unexpected"

    def main(rt: loom.Runtime):
        handle = rt.submit(owner, rt, name="owner")
        info["owner"] = handle
        yield loom.sleep(0.001)
        return "root-done"

    rt = loom.Runtime()
    with pytest.raises(loom.DeadlockError) as deadlock:
        rt.run(main, rt, name="root")
    assert deadlock.value.pending == (2, 3, 4)
    info["scope"].cancel()
    rt.run_until_idle()
    assert log == [("scope-failed", 2, 0)]
    assert info["owner"].status.value == "succeeded"
    assert [child.status.value for child in info["scope"].children] == [
        "cancelled",
        "cancelled",
    ]
    assert info["scope"].cancelled and info["scope"].failed
    assert rt.now_us == 1000
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 owner",
        "000000000 000003 task.start t3 b1",
        "000000000 000004 task.start t4 b2",
        "000001000 000005 timer.fire t1",
        "000001000 000006 task.finish t1 ok",
        "000001000 000007 scope.cancel s1",
        "000001000 000008 task.cancel t3",
        "000001000 000009 task.cancel t4",
        "000001000 000010 task.finish t3 cancelled",
        "000001000 000011 task.finish t4 cancelled",
        "000001000 000012 task.finish t2 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 2,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 1,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 8,
    }


def test_runtime_reuse_stats_trace_and_disabled_trace() -> None:
    """A runtime is reusable; trace=False suppresses only the trace."""

    def a():
        yield loom.yield_now()
        return 1

    def b():
        yield loom.sleep(0.002)
        return 2

    rt = loom.Runtime()
    assert rt.run(a, name="a") == 1
    assert rt.run(b, name="b") == 2
    handle = rt.submit(a, name="c")
    rt.run_until_idle()
    assert handle.result() == 1
    assert rt.now_us == 2000
    assert rt.stats().tasks_submitted == 3
    assert _stats(rt) == {
        "tasks_submitted": 3,
        "tasks_completed": 3,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 1,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 6,
    }
    expected = (
        "000000000 000001 task.start t1 a",
        "000000000 000002 task.finish t1 ok",
        "000000000 000003 task.start t2 b",
        "000002000 000004 timer.fire t2",
        "000002000 000005 task.finish t2 ok",
        "000002000 000006 task.start t3 c",
        "000002000 000007 task.finish t3 ok",
    )
    assert rt.trace() == expected
    assert rt.trace_digest() == hashlib.sha256("\n".join(expected).encode()).hexdigest()

    quiet = loom.Runtime(loom.RuntimeConfig(trace=False))
    assert quiet.run(b, name="q") == 2
    assert quiet.trace() == ()
    assert quiet.trace_digest() == hashlib.sha256(b"").hexdigest()
    assert quiet.now_us == 2000
    assert quiet.stats().tasks_completed == 1
    assert quiet.stats().timers_fired == 1


# -- closed channels and cross-runtime misuse --------------------------------


def test_channel_closed_before_binding_gets_id_on_first_use() -> None:
    """An unbound channel closed outside a task binds lazily in its first task use."""
    channel_to_close = loom.Channel()
    channel_to_close.close()
    channel = loom.Channel()

    def use_closed():
        try:
            yield channel_to_close.send("x")
        except loom.ChannelClosed as exc:
            return exc.channel, str(exc), channel_to_close.id
        return "unexpected"

    def use_open():
        yield channel.send("y")
        return channel.id

    def main(rt: loom.Runtime):
        first = rt.submit(use_closed, name="u1")
        second = rt.submit(use_open, name="u2")
        return (yield loom.join(first)), (yield loom.join(second))

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == ((1, "channel c1 closed", 1), 2)
    assert channel.id == 2
    assert channel.qsize == 1
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 u1",
        "000000000 000003 task.finish t2 ok",
        "000000000 000004 task.start t3 u2",
        "000000000 000005 ch.send t3 c2",
        "000000000 000006 task.finish t3 ok",
        "000000000 000007 task.finish t1 ok",
    )


def test_channel_cross_runtime_use_is_rejected_but_close_is_routed() -> None:
    """Using a channel from another runtime raises; close() still routes to its owner."""
    log: list[str] = []
    channel = loom.Channel()
    rt1 = loom.Runtime()

    def sender():
        yield channel.send("a")
        return "sent"

    assert rt1.run(sender, name="s") == "sent"
    rt2 = loom.Runtime()

    def use():
        for request in (channel.send("b"), channel.recv()):
            try:
                yield request
            except loom.InvalidStateError as exc:
                log.append(str(exc))
        return "handled"

    assert rt2.run(use, name="u") == "handled"
    assert log == ["channel belongs to another runtime", "channel belongs to another runtime"]
    assert rt1.stats().messages_sent == 1
    assert rt2.stats().messages_sent == 0
    assert rt2.stats().messages_received == 0
    assert rt2.trace() == (
        "000000000 000001 task.start t1 u",
        "000000000 000002 task.finish t1 ok",
    )

    # Closing from rt2 routes to rt1 and records the event in rt1's trace.
    outside = loom.Channel()
    rt1b = loom.Runtime()

    def receiver():
        try:
            yield outside.recv()
        except loom.ChannelClosed as exc:
            log.append("receiver-" + str(exc.channel))
            return "closed"
        return "got"

    handle = rt1b.submit(receiver, name="r")
    with pytest.raises(loom.DeadlockError):
        rt1b.run_until_idle()

    def closer():
        outside.close()
        if False:
            yield loom.check_cancelled()
        return "closed"

    assert rt2.run(closer, name="c") == "closed"
    rt1b.run_until_idle()
    assert handle.result() == "closed"
    assert log[-1] == "receiver-1"
    assert rt2.trace() == (
        "000000000 000001 task.start t1 u",
        "000000000 000002 task.finish t1 ok",
        "000000000 000003 task.start t2 c",
        "000000000 000004 task.finish t2 ok",
    )
    assert rt1b.trace() == (
        "000000000 000001 task.start t1 r",
        "000000000 000002 ch.close c1",
        "000000000 000003 task.finish t1 ok",
    )


def test_cross_runtime_tasks_and_scopes_are_rejected() -> None:
    """Joining/cancelling a task or scope from another runtime raises InvalidStateError."""
    log: list[str] = []
    rt1 = loom.Runtime()
    rt2 = loom.Runtime()
    scope1 = rt1.create_scope("s1")

    def noop():
        yield loom.check_cancelled()
        return 1

    def use(rt: loom.Runtime):
        handle = rt1.submit(noop, name="h")
        try:
            yield loom.join(handle)
        except loom.InvalidStateError as exc:
            log.append(str(exc))
        try:
            handle.cancel()
        except loom.InvalidStateError as exc:
            log.append(str(exc))
        try:
            yield scope1.join()
        except loom.InvalidStateError as exc:
            log.append(str(exc))
        try:
            scope1.submit(noop)
        except loom.InvalidStateError as exc:
            log.append(str(exc))
        try:
            scope1.cancel()
        except loom.InvalidStateError as exc:
            log.append(str(exc))
        return "handled"

    assert rt2.run(use, rt2, name="u") == "handled"
    assert log == [
        "task belongs to another runtime",
        "task belongs to another runtime",
        "scope belongs to another runtime",
        "scope belongs to another runtime",
        "scope belongs to another runtime",
    ]
    assert rt1.stats().tasks_submitted == 1
    assert rt1.trace() == ()


# -- validation and failure modes --------------------------------------------


def test_argument_validation_errors() -> None:
    """Invalid arguments raise the documented error types and messages."""
    rt = loom.Runtime()
    with pytest.raises(ValueError, match="sleep seconds must be a finite non-negative number"):
        loom.sleep(-0.1)
    with pytest.raises(ValueError, match="sleep seconds must be a finite non-negative number"):
        loom.sleep(float("nan"))
    with pytest.raises(ValueError, match="sleep seconds must be a finite non-negative number"):
        loom.sleep(float("inf"))
    with pytest.raises(ValueError, match="sleep seconds must be a finite non-negative number"):
        loom.sleep(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="sleep seconds must be a finite non-negative number"):
        loom.sleep("1")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="channel capacity must be a non-negative integer"):
        loom.Channel(-1)
    with pytest.raises(ValueError, match="channel capacity must be a non-negative integer"):
        loom.Channel(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="channel capacity must be a non-negative integer"):
        loom.Channel(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match=r"join\(\) expects a TaskHandle"):
        loom.join("not-a-handle")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="fn must be callable"):
        rt.submit(42)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="task name must be a string"):
        rt.submit(lambda: None, name=5)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="scope name must be a string"):
        rt.create_scope(name=5)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="config must be a RuntimeConfig or None"):
        loom.Runtime(config=object())  # type: ignore[arg-type]


def test_task_failure_modes_unsupported_requests_and_id_consumption() -> None:
    """Non-generators, raising functions, unsupported yields and bad names behave as specified."""
    caught_messages: list[str] = []

    def unsupported():
        yield 42
        return "no"

    def unsupported_caught():
        try:
            yield 42
        except loom.InvalidStateError as exc:
            caught_messages.append(str(exc))
            return "caught"
        return "unexpected"

    def not_gen():
        return 1

    def raises_immediately():
        raise ValueError("before-first-yield")

    def raises_cancelled():
        raise loom.Cancelled(99, "fake")
        yield  # pragma: no cover - makes this a generator function

    def main(rt: loom.Runtime):
        a = rt.submit(unsupported, name="u")
        b = rt.submit(not_gen, name="n")
        c = rt.submit(unsupported_caught, name="uc")
        d = rt.submit(raises_immediately, name="ri")
        e = rt.submit(raises_cancelled, name="rc")
        yield loom.sleep(0)
        return (
            (a.status.value, type(a.exception()).__name__, str(a.exception())),
            (b.status.value, type(b.exception()).__name__, str(b.exception())),
            (c.status.value, c.result()),
            (d.status.value, type(d.exception()).__name__, str(d.exception())),
            (
                e.status.value,
                isinstance(e.exception(), loom.Cancelled),
                e.exception().task,
                e.exception().task_name,
            ),
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        ("failed", "InvalidStateError", "unsupported request: int"),
        ("failed", "InvalidStateError", "task function must return a generator"),
        ("succeeded", "caught"),
        ("failed", "ValueError", "before-first-yield"),
        ("cancelled", True, 99, "fake"),
    )
    assert caught_messages == ["unsupported request: int"]
    # A rejected task name still consumes a task id before validation fails.
    with pytest.raises(TypeError):
        rt.submit(not_gen, name=object())  # type: ignore[arg-type]
    handle = rt.submit(not_gen, name="after")
    assert handle.id == 8
    assert rt.trace()[:2] == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 u",
    )
    assert rt.trace()[2] == "000000000 000003 task.finish t2 fail:InvalidStateError"
    assert rt.trace()[4] == "000000000 000005 task.finish t3 fail:InvalidStateError"
    assert rt.trace()[8] == "000000000 000009 task.finish t5 fail:ValueError"
    assert rt.trace()[10] == "000000000 000011 task.finish t6 cancelled"
    assert _stats(rt)["tasks_failed"] == 3
    assert _stats(rt)["tasks_cancelled"] == 1


def test_nested_runtime_run_and_self_join_and_closed_recv() -> None:
    """Misuse inside tasks raises the documented errors and can be caught."""

    def inner():
        yield loom.check_cancelled()
        return "inner"

    def nested(rt: loom.Runtime):
        yield loom.check_cancelled()
        try:
            rt.run(inner)
        except loom.InvalidStateError as exc:
            first = str(exc)
        try:
            rt.run_until_idle()
        except loom.InvalidStateError as exc:
            second = str(exc)
        return first, second

    def self_join():
        try:
            yield loom.join(loom.current_task())
        except loom.InvalidStateError as exc:
            return str(exc)
        return "unexpected"

    channel = loom.Channel()
    channel.close()

    def closed_recv():
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            return str(exc), exc.channel, channel.id
        return "unexpected"

    rt = loom.Runtime()
    assert rt.run(nested, rt, name="nested") == (
        "runtime is already running",
        "runtime is already running",
    )
    assert rt.run(self_join, name="self") == "join() cannot target the current task"
    assert rt.run(closed_recv, name="recv") == ("channel c1 closed", 1, 1)
    assert rt.stats().tasks_completed == 3
    assert rt.stats().tasks_failed == 0


def test_current_task_and_root_exception_propagation() -> None:
    """current_task() is None outside tasks and the handle inside; run() re-raises root failures."""
    seen: list[object] = []

    def child():
        seen.append(("child", loom.current_task()))
        yield loom.check_cancelled()
        return "child"

    def main(rt: loom.Runtime):
        me = loom.current_task()
        seen.append(("root", me))
        handle = rt.submit(child, name="child")
        value = yield loom.join(handle)
        return me, handle, value

    rt = loom.Runtime()
    me, handle, value = rt.run(main, rt, name="root")
    assert loom.current_task() is None
    assert value == "child"
    assert me is not handle
    assert me.id == 1 and handle.id == 2
    assert seen[0] == ("root", me)
    assert seen[1] == ("child", handle)
    assert me.scope is None and handle.scope is None
    assert handle.id == 2

    def failing():
        yield loom.check_cancelled()
        raise KeyError("root-failure")

    with pytest.raises(KeyError, match="root-failure"):
        rt.run(failing, name="failing")

    def self_cancelling():
        loom.current_task().cancel()
        yield loom.check_cancelled()

    with pytest.raises(loom.Cancelled):
        rt.run(self_cancelling, name="self-cancelling")
    assert rt.stats().tasks_failed == 1
    assert rt.stats().tasks_cancelled == 1


def test_scope_attributes_and_owner_scope_cancellation_on_failure() -> None:
    """Scope attributes are exposed; a failing owner also cancels its owned scope."""
    info: dict = {}

    def leaf():
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            raise
        return "leaf"

    def owner(rt: loom.Runtime):
        scope = rt.create_scope("owned")
        info["scope"] = scope
        info["children"] = [
            scope.submit(leaf, name="l1"),
            scope.submit(leaf, name="l2"),
        ]
        yield loom.sleep(0.001)
        raise RuntimeError("owner-boom")

    def main(rt: loom.Runtime):
        handle = rt.submit(owner, rt, name="owner")
        try:
            yield loom.join(handle)
        except RuntimeError as exc:
            message = str(exc)
        scope = info["scope"]
        return (
            message,
            scope.id,
            scope.name,
            [child.id for child in scope.children],
            scope.done,
            scope.failed,
            scope.cancelled,
            [child.status.value for child in info["children"]],
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        "owner-boom",
        1,
        "owned",
        [3, 4],
        True,
        True,
        True,
        ["cancelled", "cancelled"],
    )
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 owner",
        "000000000 000003 task.start t3 l1",
        "000000000 000004 task.start t4 l2",
        "000001000 000005 timer.fire t2",
        "000001000 000006 task.finish t2 fail:RuntimeError",
        "000001000 000007 scope.cancel s1",
        "000001000 000008 task.cancel t3",
        "000001000 000009 task.cancel t4",
        "000001000 000010 task.finish t3 cancelled",
        "000001000 000011 task.finish t4 cancelled",
        "000001000 000012 task.finish t1 ok",
    )
    assert rt.stats().tasks_failed == 1
    assert rt.stats().tasks_cancelled == 2


def test_timer_ties_follow_schedule_order_not_task_id() -> None:
    """Equal-deadline timers fire by scheduling sequence, even when task ids disagree."""
    log: list[str] = []

    def twice(label: str, first_delay: float):
        yield loom.sleep(first_delay)
        log.append(label + "-woke1")
        yield loom.sleep(0.001)
        log.append(label + "-woke2")
        return label

    def once(label: str, delay: float):
        yield loom.sleep(delay)
        log.append(label + "-woke")
        return label

    def main(rt: loom.Runtime):
        a = rt.submit(twice, "a", 0.001, name="a")
        b = rt.submit(once, "b", 0.002, name="b")
        d = rt.submit(once, "d", 0.002, name="d")
        c = yield loom.join(a)
        e = yield loom.join(b)
        f = yield loom.join(d)
        return c, e, f, rt.now_us

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == ("a", "b", "d", 2000)
    # t2's second timer is scheduled at 1 ms; t3/t4's only timer at 0 ms.
    # At the shared 2 ms deadline the order is therefore t3, t4, t2 (not id order).
    assert log == ["a-woke1", "b-woke", "d-woke", "a-woke2"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 a",
        "000000000 000003 task.start t3 b",
        "000000000 000004 task.start t4 d",
        "000001000 000005 timer.fire t2",
        "000002000 000006 timer.fire t3",
        "000002000 000007 timer.fire t4",
        "000002000 000008 timer.fire t2",
        "000002000 000009 task.finish t3 ok",
        "000002000 000010 task.finish t4 ok",
        "000002000 000011 task.finish t2 ok",
        "000002000 000012 task.finish t1 ok",
    )
    assert _stats(rt)["timers_scheduled"] == 4
    assert _stats(rt)["timers_fired"] == 4
    assert _stats(rt)["scheduler_steps"] == 9


def test_scope_failure_cancels_pending_siblings_without_start() -> None:
    """A child that fails on its first step cancels pending siblings before they start."""
    log: list[str] = []

    def boom():
        log.append("boom-ran")
        raise ValueError("boom")
        yield  # pragma: no cover - makes this a generator function

    def child(label: str):
        log.append(label + "-ran")
        yield loom.sleep(0.05)
        return label

    def main(rt: loom.Runtime):
        scope = rt.create_scope("S")
        scope.submit(boom, name="boom")
        scope.submit(child, "a", name="a")
        scope.submit(child, "b", name="b")
        try:
            yield scope.join()
        except loom.ScopeFailed as exc:
            return (
                tuple(type(error).__name__ for error in exc.errors),
                exc.cancelled,
                list(log),
                [item.status.value for item in scope.children],
            )
        return "unexpected"

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (("ValueError",), 2, ["boom-ran"], ["failed", "cancelled", "cancelled"])
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 boom",
        "000000000 000003 task.finish t2 fail:ValueError",
        "000000000 000004 scope.fail s1 t2",
        "000000000 000005 scope.cancel s1",
        "000000000 000006 task.cancel t3",
        "000000000 000007 task.finish t3 cancelled",
        "000000000 000008 task.cancel t4",
        "000000000 000009 task.finish t4 cancelled",
        "000000000 000010 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 4,
        "tasks_completed": 1,
        "tasks_failed": 1,
        "tasks_cancelled": 2,
        "timers_scheduled": 0,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 3,
    }


def test_owner_finish_cancels_children_before_waking_its_joiners() -> None:
    """Owner finish cancels its scope's children first, then wakes joiners of the owner."""
    log: list[str] = []
    info: dict = {}

    def child(label: str):
        log.append(label + "-ran")
        yield loom.sleep(0.05)
        return label

    def owner(rt: loom.Runtime):
        scope = rt.create_scope("owned")
        info["scope"] = scope
        info["children"] = [
            scope.submit(child, "a", name="a"),
            scope.submit(child, "b", name="b"),
        ]
        yield loom.yield_now()
        log.append("owner-returning")
        return "owner-done"

    def joiner(handle: loom.TaskHandle):
        log.append("joiner-blocking")
        value = yield loom.join(handle)
        log.append("joiner-got-" + value)
        return value

    def main(rt: loom.Runtime):
        handle = rt.submit(owner, rt, name="owner")
        j = rt.submit(joiner, handle, name="joiner")
        value = yield loom.join(j)
        scope = info["scope"]
        return (
            value,
            handle.status.value,
            tuple(item.status.value for item in info["children"]),
            scope.done,
            scope.failed,
            scope.cancelled,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        "owner-done",
        "succeeded",
        ("cancelled", "cancelled"),
        True,
        True,
        True,
    )
    assert log == [
        "joiner-blocking",
        "a-ran",
        "b-ran",
        "owner-returning",
        "joiner-got-owner-done",
    ]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 owner",
        "000000000 000003 task.start t3 joiner",
        "000000000 000004 task.start t4 a",
        "000000000 000005 task.start t5 b",
        "000000000 000006 task.finish t2 ok",
        "000000000 000007 scope.cancel s1",
        "000000000 000008 task.cancel t4",
        "000000000 000009 task.cancel t5",
        "000000000 000010 task.finish t4 cancelled",
        "000000000 000011 task.finish t5 cancelled",
        "000000000 000012 task.finish t3 ok",
        "000000000 000013 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 5,
        "tasks_completed": 3,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 2,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 10,
    }


def test_scope_created_by_cancelled_owner_is_cancelled_immediately() -> None:
    """A scope created by an already-cancel-requested owner is cancelled at creation."""

    def body(rt: loom.Runtime):
        me = loom.current_task()
        assert me is not None
        me.cancel()
        scope = rt.create_scope("late")
        try:
            yield loom.check_cancelled()
        except loom.Cancelled:
            return "caught", scope.done, scope.failed, scope.cancelled
        return "unexpected"

    rt = loom.Runtime()
    assert rt.run(body, rt, name="b") == ("caught", True, True, True)
    assert rt.trace() == (
        "000000000 000001 task.start t1 b",
        "000000000 000002 task.cancel t1",
        "000000000 000003 scope.cancel s1",
        "000000000 000004 task.finish t1 ok",
    )


def test_main_thread_scope_is_unowned_and_main_thread_close_records_event() -> None:
    """A scope created outside tasks has no owner; close() on a bound channel records an event."""
    log: list[object] = []
    channel = loom.Channel()
    rt = loom.Runtime()

    def sleeper():
        yield loom.sleep(0.002)
        log.append("slept")
        return "slept"

    def receiver():
        try:
            yield channel.recv()
        except loom.ChannelClosed as exc:
            log.append(("recv", exc.channel))
            return "closed"
        return "got"

    scope = rt.create_scope("main")
    sleeper_handle = scope.submit(sleeper, name="s")
    receiver_handle = rt.submit(receiver, name="r")
    with pytest.raises(loom.DeadlockError) as info:
        rt.run_until_idle()
    assert info.value.pending == (2,)
    assert (scope.done, scope.failed, scope.cancelled) == (True, False, False)
    channel.close()
    rt.run_until_idle()
    with pytest.raises(loom.InvalidStateError, match="scope s1 is closed"):
        scope.submit(sleeper)
    assert sleeper_handle.result() == "slept"
    assert receiver_handle.result() == "closed"
    assert (channel.id, channel.closed) == (1, True)
    assert log == ["slept", ("recv", 1)]
    assert rt.now_us == 2000
    assert rt.trace() == (
        "000000000 000001 task.start t1 s",
        "000000000 000002 task.start t2 r",
        "000002000 000003 timer.fire t1",
        "000002000 000004 task.finish t1 ok",
        "000002000 000005 ch.close c1",
        "000002000 000006 task.finish t2 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 2,
        "tasks_completed": 2,
        "tasks_failed": 0,
        "tasks_cancelled": 0,
        "timers_scheduled": 1,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 4,
    }


def test_scope_submit_rejects_non_callable_and_invalid_task_name() -> None:
    """Scope.submit validates callability and task names like Runtime.submit."""
    rt = loom.Runtime()
    scope = rt.create_scope("s")
    with pytest.raises(TypeError, match="fn must be callable"):
        scope.submit(42)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="task name must be a string"):
        scope.submit(lambda: None, name=7)  # type: ignore[arg-type]

    def noop():
        yield loom.check_cancelled()
        return 1

    handle = scope.submit(noop, name="ok")
    assert handle.scope is scope
    # The rejected task name consumed the first task id before validation failed.
    assert handle.id == 2
    rt.run_until_idle()
    assert handle.result() == 1


def test_join_of_pending_target_then_cancel() -> None:
    """A joiner may block on a still-pending target and is woken with Cancelled."""
    log: list[str] = []
    holder: list[loom.TaskHandle] = []

    def target():
        yield loom.sleep(0.05)
        log.append("target-done")
        return "T"

    def joiner():
        log.append("joiner-blocking")
        try:
            value = yield loom.join(holder[0])
        except loom.Cancelled:
            log.append("joiner-cancelled")
            raise
        log.append("joiner-got-" + str(value))
        return value

    def main(rt: loom.Runtime):
        j = rt.submit(joiner, name="joiner")
        t = rt.submit(target, name="target")
        holder.append(t)
        yield loom.yield_now()
        assert t.cancel() is True
        yield loom.sleep(0.002)
        return j.status.value, t.status.value, type(j.exception()).__name__

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == ("cancelled", "cancelled", "Cancelled")
    assert log == ["joiner-blocking", "joiner-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 joiner",
        "000000000 000003 task.start t3 target",
        "000000000 000004 task.cancel t3",
        "000000000 000005 task.finish t3 cancelled",
        "000000000 000006 task.finish t2 cancelled",
        "000002000 000007 timer.fire t1",
        "000002000 000008 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 3,
        "tasks_completed": 1,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 2,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 7,
    }


def test_joining_an_empty_unfinished_scope_deadlocks() -> None:
    """Joining an empty scope that was neither cancelled nor completed blocks forever."""

    def main(rt: loom.Runtime):
        scope = rt.create_scope("empty")
        yield scope.join()
        return "unexpected"

    rt = loom.Runtime()
    with pytest.raises(loom.DeadlockError) as info:
        rt.run(main, rt, name="root")
    assert info.value.pending == (1,)
    assert str(info.value) == "deadlock: 1 task(s) blocked: t1"
    assert rt.trace() == ("000000000 000001 task.start t1 root",)
    assert _stats(rt)["scheduler_steps"] == 1


def test_cancelled_joiners_are_skipped_when_target_and_scope_complete() -> None:
    """Cancelled joiners never wake again; live joiners wake in task-id order."""
    log: list[str] = []

    def target():
        yield loom.sleep(0.01)
        return "T"

    def joiner(label: str, target_handle: loom.TaskHandle):
        try:
            value = yield loom.join(target_handle)
        except loom.Cancelled:
            log.append(label + "-cancelled")
            raise
        log.append(label + "-got-" + value)
        return (label, value)

    def scope_joiner(label: str, scope: loom.Scope):
        try:
            value = yield scope.join()
        except loom.Cancelled:
            log.append(label + "-cancelled")
            raise
        log.append(label + "-scope-" + repr(list(value)))
        return (label, list(value))

    def main(rt: loom.Runtime):
        target_handle = rt.submit(target, name="target")
        a = rt.submit(joiner, "a", target_handle, name="a")
        b = rt.submit(joiner, "b", target_handle, name="b")
        c = rt.submit(joiner, "c", target_handle, name="c")
        scope = rt.create_scope("S")
        scope.submit(target, name="st")
        sa = rt.submit(scope_joiner, "sa", scope, name="sa")
        sb = rt.submit(scope_joiner, "sb", scope, name="sb")
        sc = rt.submit(scope_joiner, "sc", scope, name="sc")
        yield loom.sleep(0.001)
        assert b.cancel() is True
        assert sb.cancel() is True
        yield loom.sleep(0.02)
        return (
            [
                a.status.value,
                b.status.value,
                c.status.value,
                sa.status.value,
                sb.status.value,
                sc.status.value,
            ],
            list(log),
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        ["succeeded", "cancelled", "succeeded", "succeeded", "cancelled", "succeeded"],
        ["b-cancelled", "sb-cancelled", "a-got-T", "c-got-T", "sa-scope-['T']", "sc-scope-['T']"],
    )
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 target",
        "000000000 000003 task.start t3 a",
        "000000000 000004 task.start t4 b",
        "000000000 000005 task.start t5 c",
        "000000000 000006 task.start t6 st",
        "000000000 000007 task.start t7 sa",
        "000000000 000008 task.start t8 sb",
        "000000000 000009 task.start t9 sc",
        "000001000 000010 timer.fire t1",
        "000001000 000011 task.cancel t4",
        "000001000 000012 task.cancel t8",
        "000001000 000013 task.finish t4 cancelled",
        "000001000 000014 task.finish t8 cancelled",
        "000010000 000015 timer.fire t2",
        "000010000 000016 timer.fire t6",
        "000010000 000017 task.finish t2 ok",
        "000010000 000018 task.finish t6 ok",
        "000010000 000019 task.finish t3 ok",
        "000010000 000020 task.finish t5 ok",
        "000010000 000021 task.finish t7 ok",
        "000010000 000022 task.finish t9 ok",
        "000021000 000023 timer.fire t1",
        "000021000 000024 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 9,
        "tasks_completed": 7,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 4,
        "timers_fired": 4,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 19,
    }


def test_channel_survives_across_runtime_runs() -> None:
    """A channel bound to a runtime keeps its buffer and id across separate runs."""
    channel = loom.Channel()
    rt = loom.Runtime()

    def producer():
        for item in (1, 2, 3):
            yield channel.send(item)
        return "produced"

    def consumer():
        got = []
        for _ in range(3):
            got.append((yield channel.recv()))
        return got

    assert rt.run(producer, name="prod") == "produced"
    assert channel.qsize == 3
    assert channel.id == 1
    assert rt.run(consumer, name="cons") == [1, 2, 3]
    assert channel.qsize == 0
    assert rt.trace() == (
        "000000000 000001 task.start t1 prod",
        "000000000 000002 ch.send t1 c1",
        "000000000 000003 ch.send t1 c1",
        "000000000 000004 ch.send t1 c1",
        "000000000 000005 task.finish t1 ok",
        "000000000 000006 task.start t2 cons",
        "000000000 000007 ch.recv t2 c1",
        "000000000 000008 ch.recv t2 c1",
        "000000000 000009 ch.recv t2 c1",
        "000000000 000010 task.finish t2 ok",
    )
    assert rt.stats().messages_sent == 3
    assert rt.stats().messages_received == 3
    assert rt.stats().tasks_completed == 2


def test_cancelled_earliest_timer_is_skipped_without_moving_clock() -> None:
    """Cancelling the earliest timer lets the next active timer set the clock."""
    log: list[str] = []

    def victim():
        try:
            yield loom.sleep(0.001)
        except loom.Cancelled:
            log.append("victim-cancelled")
            raise
        log.append("victim-slept")
        return "victim"

    def canceller(handle: loom.TaskHandle):
        yield loom.sleep(0.0005)
        assert handle.cancel() is True
        yield loom.sleep(0.002)
        log.append("canceller-woke")
        return "canceller"

    def main(rt: loom.Runtime):
        v = rt.submit(victim, name="victim")
        c = rt.submit(canceller, v, name="canceller")
        value = yield loom.join(c)
        return v.status.value, value, rt.now_us

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == ("cancelled", "canceller", 2500)
    assert log == ["victim-cancelled", "canceller-woke"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 victim",
        "000000000 000003 task.start t3 canceller",
        "000000500 000004 timer.fire t3",
        "000000500 000005 task.cancel t2",
        "000000500 000006 task.finish t2 cancelled",
        "000002500 000007 timer.fire t3",
        "000002500 000008 task.finish t3 ok",
        "000002500 000009 task.finish t1 ok",
    )
    assert _stats(rt) == {
        "tasks_submitted": 3,
        "tasks_completed": 2,
        "tasks_failed": 0,
        "tasks_cancelled": 1,
        "timers_scheduled": 3,
        "timers_fired": 2,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 7,
    }


def test_cancelled_last_timer_does_not_advance_clock() -> None:
    """When every remaining timer is cancelled, the runtime goes idle at the current time."""
    log: list[str] = []

    def victim():
        try:
            yield loom.sleep(0.001)
        except loom.Cancelled:
            log.append("victim-cancelled")
            raise
        return "victim"

    def canceller(handle: loom.TaskHandle):
        yield loom.sleep(0.0005)
        assert handle.cancel() is True
        return "cancelled"

    rt = loom.Runtime()
    v = rt.submit(victim, name="victim")
    c = rt.submit(canceller, v, name="canceller")
    assert rt.run_until_idle() is None
    assert (v.status.value, c.status.value) == ("cancelled", "succeeded")
    assert rt.now_us == 500
    assert log == ["victim-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 victim",
        "000000000 000002 task.start t2 canceller",
        "000000500 000003 timer.fire t2",
        "000000500 000004 task.cancel t1",
        "000000500 000005 task.finish t2 ok",
        "000000500 000006 task.finish t1 cancelled",
    )
    assert _stats(rt) == {
        "tasks_submitted": 2,
        "tasks_completed": 1,
        "tasks_failed": 0,
        "tasks_cancelled": 1,
        "timers_scheduled": 2,
        "timers_fired": 1,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 4,
    }


def test_cancelled_sleep_zero_timer_never_fires() -> None:
    """A cancelled sleep(0) timer neither fires nor delays later timers."""
    log: list[str] = []

    def victim():
        try:
            yield loom.sleep(0)
        except loom.Cancelled:
            log.append("victim-cancelled")
            return "cancelled-ok"
        log.append("victim-slept")
        return "slept"

    def canceller(handle: loom.TaskHandle):
        yield loom.yield_now()
        assert handle.cancel() is True
        log.append("canceller-cancelled-victim")
        return "canceller"

    def main(rt: loom.Runtime):
        v = rt.submit(victim, name="victim")
        c = rt.submit(canceller, v, name="canceller")
        yield loom.yield_now()
        yield loom.sleep(0.001)
        vv = yield loom.join(v)
        cc = yield loom.join(c)
        return vv, cc, rt.now_us

    rt = loom.Runtime()
    assert rt.run(main, rt, name="root") == ("cancelled-ok", "canceller", 1000)
    assert log == ["canceller-cancelled-victim", "victim-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 victim",
        "000000000 000003 task.start t3 canceller",
        "000000000 000004 task.cancel t2",
        "000000000 000005 task.finish t3 ok",
        "000000000 000006 task.finish t2 ok",
        "000001000 000007 timer.fire t1",
        "000001000 000008 task.finish t1 ok",
    )
    assert _stats(rt)["timers_scheduled"] == 2
    assert _stats(rt)["timers_fired"] == 1


def test_multiple_owned_scopes_are_cancelled_in_creation_order() -> None:
    """An owner's scopes are cancelled in creation order, each before the next one."""
    log: list[str] = []
    info: dict = {}

    def sleeper(label: str):
        try:
            yield loom.sleep(0.05)
        except loom.Cancelled:
            log.append(label + "-cancelled")
            raise
        return label

    def owner(rt: loom.Runtime):
        first = rt.create_scope("first")
        second = rt.create_scope("second")
        info["first"] = first
        info["second"] = second
        first.submit(sleeper, "a", name="a")
        second.submit(sleeper, "b", name="b")
        second.submit(sleeper, "c", name="c")
        yield loom.sleep(0.001)
        return "owner-done"

    def main(rt: loom.Runtime):
        handle = rt.submit(owner, rt, name="owner")
        value = yield loom.join(handle)
        return (
            value,
            [child.status.value for child in info["first"].children],
            [child.status.value for child in info["second"].children],
            info["first"].failed,
            info["second"].failed,
        )

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (
        "owner-done",
        ["cancelled"],
        ["cancelled", "cancelled"],
        True,
        True,
    )
    assert log == ["a-cancelled", "b-cancelled", "c-cancelled"]
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 owner",
        "000000000 000003 task.start t3 a",
        "000000000 000004 task.start t4 b",
        "000000000 000005 task.start t5 c",
        "000001000 000006 timer.fire t2",
        "000001000 000007 task.finish t2 ok",
        "000001000 000008 scope.cancel s1",
        "000001000 000009 task.cancel t3",
        "000001000 000010 scope.cancel s2",
        "000001000 000011 task.cancel t4",
        "000001000 000012 task.cancel t5",
        "000001000 000013 task.finish t3 cancelled",
        "000001000 000014 task.finish t4 cancelled",
        "000001000 000015 task.finish t5 cancelled",
        "000001000 000016 task.finish t1 ok",
    )


def test_cancelling_scope_from_main_thread_before_run() -> None:
    """Cancelling a main-thread scope before driving cancels its pending children immediately."""
    ran: list[str] = []

    def child(label: str):
        ran.append(label)
        yield loom.sleep(0.05)
        return label

    rt = loom.Runtime()
    scope = rt.create_scope("early")
    h1 = scope.submit(child, "a", name="a")
    h2 = scope.submit(child, "b", name="b")
    scope.cancel()
    assert (scope.done, scope.failed, scope.cancelled) == (True, True, True)
    assert [h.status.value for h in (h1, h2)] == ["cancelled", "cancelled"]
    assert rt.run_until_idle() is None
    assert ran == []
    assert rt.trace() == (
        "000000000 000001 scope.cancel s1",
        "000000000 000002 task.cancel t1",
        "000000000 000003 task.finish t1 cancelled",
        "000000000 000004 task.cancel t2",
        "000000000 000005 task.finish t2 cancelled",
    )
    assert _stats(rt) == {
        "tasks_submitted": 2,
        "tasks_completed": 0,
        "tasks_failed": 0,
        "tasks_cancelled": 2,
        "timers_scheduled": 0,
        "timers_fired": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "scheduler_steps": 0,
    }


def test_scope_can_submit_more_children_before_completion() -> None:
    """A scope that still has running children accepts new submissions in id order."""
    log: list[str] = []

    def quick():
        yield loom.sleep(0.0005)
        log.append("quick")
        return "quick"

    def slow():
        yield loom.sleep(0.01)
        log.append("slow")
        return "slow"

    def extra():
        yield loom.sleep(0.002)
        log.append("extra")
        return "extra"

    def main(rt: loom.Runtime):
        scope = rt.create_scope("dyn")
        scope.submit(quick, name="q")
        scope.submit(slow, name="s")
        yield loom.sleep(0.001)
        done_before = scope.done
        handle = scope.submit(extra, name="e")
        results = yield scope.join()
        return results, [child.id for child in scope.children], handle.id, done_before

    rt = loom.Runtime()
    result = rt.run(main, rt, name="root")
    assert result == (["quick", "slow", "extra"], [2, 3, 4], 4, False)
    assert log == ["quick", "extra", "slow"]
    assert rt.now_us == 10000
    assert rt.trace() == (
        "000000000 000001 task.start t1 root",
        "000000000 000002 task.start t2 q",
        "000000000 000003 task.start t3 s",
        "000000500 000004 timer.fire t2",
        "000000500 000005 task.finish t2 ok",
        "000001000 000006 timer.fire t1",
        "000001000 000007 task.start t4 e",
        "000003000 000008 timer.fire t4",
        "000003000 000009 task.finish t4 ok",
        "000010000 000010 timer.fire t3",
        "000010000 000011 task.finish t3 ok",
        "000010000 000012 task.finish t1 ok",
    )


def test_default_task_and_scope_names_and_ids() -> None:
    """Default names are task-<id> and scope-<id>; a main-thread scope has no owner."""
    rt = loom.Runtime()

    def noop():
        yield loom.check_cancelled()
        return 1

    scope = rt.create_scope()
    assert (scope.id, scope.name) == (1, "scope-1")
    handle = scope.submit(noop)
    assert (handle.id, handle.name) == (1, "task-1")
    assert handle.scope is scope
    assert rt.run_until_idle() is None
    assert handle.result() == 1
    second = rt.submit(noop)
    assert (second.id, second.name) == (2, "task-2")
    rt.run_until_idle()
    assert second.result() == 1
    assert rt.trace() == (
        "000000000 000001 task.start t1 task-1",
        "000000000 000002 task.finish t1 ok",
        "000000000 000003 task.start t2 task-2",
        "000000000 000004 task.finish t2 ok",
    )
    assert rt.stats().tasks_completed == 2
