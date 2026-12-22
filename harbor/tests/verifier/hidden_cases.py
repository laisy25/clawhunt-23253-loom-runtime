"""Hidden behavioural cases for the LOOM verifier (not part of the starter).

Every case is written against the public module interface so that it can be run
with both the unmodified starter (oracle) and the candidate submission.  A case
returns an observation dictionary (outcome, full trace, trace digest, stats,
virtual time) and asserts explicit expectations derived from ``docs/SPEC.md``.
The verifier requires the candidate observation to equal the oracle observation
exactly and the explicit assertions to hold.
"""

from __future__ import annotations

from typing import Any


def exc_info(exc: BaseException) -> dict[str, Any]:
    """Normalise an exception into a comparable dictionary."""
    info: dict[str, Any] = {"type": type(exc).__name__, "msg": str(exc)}
    name = type(exc).__name__
    if name == "ScopeFailed":
        info["errors"] = [(type(item).__name__, str(item)) for item in exc.errors]
        info["cancelled"] = exc.cancelled
        info["scope"] = exc.scope
    elif name == "DeadlockError":
        info["pending"] = list(exc.pending)
    elif name == "Cancelled":
        info["task"] = exc.task
        info["task_name"] = exc.task_name
    elif name == "ChannelClosed":
        info["channel"] = exc.channel
    elif name == "TaskNotDone":
        info["task"] = exc.task
    return info


def normalise(value: Any) -> Any:
    """Recursively replace exception objects so two runs are comparable."""
    if isinstance(value, BaseException):
        return {"error": type(value).__name__, "msg": str(value)}
    if isinstance(value, dict):
        return {str(key): normalise(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalise(item) for item in value]
    return value


def observe(rt: Any, outcome: dict[str, Any]) -> dict[str, Any]:
    """Collect the full observable state of a runtime after a scenario."""
    return {
        "outcome": normalise(outcome),
        "trace": list(rt.trace()),
        "trace_digest": rt.trace_digest(),
        "stats": dict(vars(rt.stats())),
        "now_us": rt.now_us,
    }


def run_main(m: Any, main: Any, *args: Any) -> tuple[Any, dict[str, Any]]:
    """Create a runtime, run ``main`` and return (runtime, normalised outcome)."""
    rt = m.Runtime()
    try:
        value = rt.run(main, rt, *args, name="main")
    except BaseException as exc:  # noqa: BLE001 - outcome is data here
        return rt, {"ok": False, "error": exc_info(exc)}
    return rt, {"ok": True, "value": value}


# ---------------------------------------------------------------------------
# core cases: scheduling, timers, channels, joins, errors, stats
# ---------------------------------------------------------------------------


def case_basic_scope_fanout(m: Any) -> dict[str, Any]:
    """Scope children run in submission order; results keep submission order."""
    order: list[tuple[str, int]] = []

    def worker(index: int):
        order.append(("start", index))
        yield m.yield_now()
        yield m.sleep(0.001 * index)
        order.append(("end", index))
        return index * 2

    def main(rt: Any):
        scope = rt.create_scope("work")
        for index in range(5):
            scope.submit(worker, index, name=f"w{index}")
        return (yield scope.join())

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": [0, 2, 4, 6, 8]}, outcome
    assert order == [
        ("start", 0),
        ("start", 1),
        ("start", 2),
        ("start", 3),
        ("start", 4),
        ("end", 0),
        ("end", 1),
        ("end", 2),
        ("end", 3),
        ("end", 4),
    ], order
    obs = observe(rt, outcome)
    assert obs["now_us"] == 4000, obs["now_us"]
    assert obs["stats"]["tasks_submitted"] == 6
    assert obs["stats"]["timers_scheduled"] == 5
    assert obs["stats"]["timers_fired"] == 5
    return obs


def case_yield_round_robin(m: Any) -> dict[str, Any]:
    """yield_now rotates tasks through the FIFO ready queue."""
    order: list[str] = []

    def worker(label: str):
        for step in range(3):
            order.append(f"{label}{step}")
            yield m.yield_now()
        return label

    def main(rt: Any):
        scope = rt.create_scope()
        for label in ("a", "b", "c"):
            scope.submit(worker, label, name=label)
        return (yield scope.join())

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ["a", "b", "c"]}, outcome
    assert order == ["a0", "b0", "c0", "a1", "b1", "c1", "a2", "b2", "c2"], order
    obs = observe(rt, outcome)
    assert obs["now_us"] == 0
    assert obs["stats"]["tasks_completed"] == 4
    return obs


def case_timer_deadlines(m: Any) -> dict[str, Any]:
    """Sleepers wake in (deadline, schedule order) order and virtual time advances."""
    wake: list[str] = []

    def sleeper(label: str, delay: float):
        yield m.sleep(delay)
        wake.append(label)
        return label

    def main(rt: Any):
        scope = rt.create_scope("timers")
        scope.submit(sleeper, "a", 0.01, name="a")
        scope.submit(sleeper, "b", 0.03, name="b")
        scope.submit(sleeper, "c", 0.02, name="c")
        scope.submit(sleeper, "d", 0.01, name="d")
        scope.submit(sleeper, "e", 0.04, name="e")
        values = yield scope.join()
        return values, rt.now_us

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": (["a", "b", "c", "d", "e"], 40000)}, outcome
    assert wake == ["a", "d", "c", "b", "e"], wake
    obs = observe(rt, outcome)
    fires = [line for line in obs["trace"] if " timer.fire " in line]
    assert [line.split()[-1] for line in fires] == ["t2", "t5", "t4", "t3", "t6"], fires
    assert [line.split()[0] for line in fires] == [
        "000010000",
        "000010000",
        "000020000",
        "000030000",
        "000040000",
    ], fires
    return obs


def case_sleep_zero_ordering(m: Any) -> dict[str, Any]:
    """sleep(0) runs after ready tasks and before later timers."""
    order: list[str] = []

    def zero(label: str):
        yield m.sleep(0)
        order.append(label)
        return label

    def yielder(label: str):
        order.append(label + "-0")
        yield m.yield_now()
        yield m.yield_now()
        order.append(label + "-1")
        return label

    def main(rt: Any):
        scope = rt.create_scope()
        scope.submit(zero, "z1", name="z1")
        scope.submit(yielder, "y", name="y")
        scope.submit(zero, "z2", name="z2")
        return (yield scope.join())

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ["z1", "y", "z2"]}, outcome
    assert order == ["y-0", "y-1", "z1", "z2"], order
    obs = observe(rt, outcome)
    assert obs["now_us"] == 0
    fires = [line for line in obs["trace"] if " timer.fire " in line]
    assert [line.split()[-1] for line in fires] == ["t2", "t4"], fires
    return obs


def case_channel_unbounded_multi(m: Any) -> dict[str, Any]:
    """An unbounded channel preserves FIFO across multiple producers and consumers."""
    received: list[int] = []

    def producer(pid: int):
        for offset in range(3):
            yield ch.send(pid * 10 + offset)
        return pid

    def consumer(cid: int):
        got = []
        for _ in range(3):
            got.append((yield ch.recv()))
        received.extend(got)
        return (cid, tuple(got))

    def main(rt: Any):
        scope = rt.create_scope("ch")
        for pid in range(2):
            scope.submit(producer, pid, name=f"p{pid}")
        for cid in range(2):
            scope.submit(consumer, cid, name=f"k{cid}")
        return (yield scope.join())

    ch = m.Channel()
    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": [0, 1, (0, (0, 1, 2)), (1, (10, 11, 12))],
    }, outcome
    assert received == [0, 1, 2, 10, 11, 12], received
    obs = observe(rt, outcome)
    assert ch.qsize == 0 and ch.id == 1
    assert obs["stats"]["messages_sent"] == 6
    assert obs["stats"]["messages_received"] == 6
    return obs


def case_channel_bounded_backpressure(m: Any) -> dict[str, Any]:
    """A full bounded channel blocks senders until receivers free slots."""
    received: list[int] = []
    log: list[str] = []

    def producer():
        for value in (1, 2, 3, 4, 5):
            log.append(f"send{value}-before")
            yield ch.send(value)
            log.append(f"send{value}-after")
        return "sent"

    def consumer():
        for _ in range(5):
            item = yield ch.recv()
            received.append(item)
            log.append(f"recv{item}")
        return "got"

    def main(rt: Any):
        scope = rt.create_scope()
        scope.submit(producer, name="producer")
        scope.submit(consumer, name="consumer")
        return (yield scope.join())

    ch = m.Channel(capacity=2)
    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ["sent", "got"]}, outcome
    assert received == [1, 2, 3, 4, 5], received
    assert log == [
        "send1-before",
        "send1-after",
        "send2-before",
        "send2-after",
        "send3-before",
        "recv1",
        "recv2",
        "recv3",
        "send3-after",
        "send4-before",
        "send4-after",
        "send5-before",
        "send5-after",
        "recv4",
        "recv5",
    ], log
    obs = observe(rt, outcome)
    assert obs["stats"]["messages_sent"] == 5
    assert obs["stats"]["messages_received"] == 5
    assert obs["now_us"] == 0
    return obs


def case_channel_close_drain(m: Any) -> dict[str, Any]:
    """close() wakes waiters, keeps buffered items receivable, and is idempotent."""
    seen: list[Any] = []

    def producer():
        for value in (1, 2, 3):
            yield ch.send(value)
        ch.close()
        ch.close()
        return "closed"

    def consumer():
        try:
            while True:
                seen.append((yield ch.recv()))
        except m.ChannelClosed as exc:
            seen.append(("closed", exc.channel))
            return "drained"

    def main(rt: Any):
        scope = rt.create_scope()
        scope.submit(producer, name="producer")
        scope.submit(consumer, name="consumer")
        return (yield scope.join())

    ch = m.Channel()
    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ["closed", "drained"]}, outcome
    assert seen == [1, 2, 3, ("closed", 1)], seen
    obs = observe(rt, outcome)
    closes = [line for line in obs["trace"] if " ch.close " in line]
    assert len(closes) == 1, closes
    assert obs["stats"]["messages_sent"] == 3
    assert obs["stats"]["messages_received"] == 3
    return obs


def case_channel_waiter_fifo(m: Any) -> dict[str, Any]:
    """Waiting receivers are served in blocking order, not task-id order."""
    got: list[tuple[str, int]] = []

    def receiver(label: str, delay: float):
        yield m.sleep(delay)
        item = yield ch.recv()
        got.append((label, item))
        return label

    def producer():
        yield m.sleep(0.01)
        for value in (1, 2, 3):
            yield ch.send(value)
        return "sent"

    def main(rt: Any):
        scope = rt.create_scope()
        scope.submit(receiver, "late", 0.002, name="late")
        scope.submit(receiver, "early", 0.0, name="early")
        scope.submit(receiver, "middle", 0.001, name="middle")
        scope.submit(producer, name="producer")
        return (yield scope.join())

    ch = m.Channel()
    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ["late", "early", "middle", "sent"]}, outcome
    assert got == [("early", 1), ("middle", 2), ("late", 3)], got
    return observe(rt, outcome)


def case_join_and_exception(m: Any) -> dict[str, Any]:
    """join() adopts values and re-raises target exceptions; handles expose state."""
    observed: dict[str, Any] = {}

    def good():
        yield m.sleep(0.001)
        return 7

    def bad():
        yield m.sleep(0.001)
        raise ValueError("boom")

    def cancelled():
        yield m.sleep(0.05)
        return "never"

    def main(rt: Any):
        good_handle = rt.submit(good, name="good")
        bad_handle = rt.submit(bad, name="bad")
        cancel_handle = rt.submit(cancelled, name="cancelled")
        yield m.sleep(0.002)
        cancel_handle.cancel()
        observed["good"] = (yield m.join(good_handle))
        try:
            yield m.join(bad_handle)
        except ValueError as exc:
            observed["bad"] = (type(exc).__name__, str(exc))
        try:
            yield m.join(cancel_handle)
        except m.Cancelled as exc:
            observed["cancelled"] = (type(exc).__name__, str(exc), exc.task)
        observed["statuses"] = [
            handle.status.value for handle in (good_handle, bad_handle, cancel_handle)
        ]
        observed["exceptions"] = [
            None if handle.exception() is None else type(handle.exception()).__name__
            for handle in (good_handle, bad_handle, cancel_handle)
        ]
        return observed

    rt, outcome = run_main(m, main)
    assert outcome["ok"] is True, outcome
    value = outcome["value"]
    assert value["good"] == 7, value
    assert value["bad"] == ("ValueError", "boom"), value
    assert value["cancelled"] == ("Cancelled", "task t4 cancelled", 4), value
    assert value["statuses"] == ["succeeded", "failed", "cancelled"], value
    assert value["exceptions"] == [None, "ValueError", "Cancelled"], value
    obs = observe(rt, outcome)
    assert obs["stats"]["tasks_completed"] == 2
    assert obs["stats"]["tasks_failed"] == 1
    assert obs["stats"]["tasks_cancelled"] == 1
    return obs


def case_join_multiple_joiners_id_order(m: Any) -> dict[str, Any]:
    """Joiners waiting on one task are woken in joiner task-id order."""
    order: list[str] = []

    def target():
        yield m.sleep(0.01)
        return "value"

    def joiner(label: str, delay: float):
        yield m.sleep(delay)
        value = yield m.join(handle)
        order.append(label)
        return (label, value)

    def main(rt: Any):
        nonlocal handle
        handle = rt.submit(target, name="target")
        scope = rt.create_scope()
        scope.submit(joiner, "j2", 0.001, name="j2")
        scope.submit(joiner, "j3", 0.0, name="j3")
        scope.submit(joiner, "j4", 0.002, name="j4")
        return (yield scope.join())

    handle = None
    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": [("j2", "value"), ("j3", "value"), ("j4", "value")],
    }, outcome
    assert order == ["j2", "j3", "j4"], order
    return observe(rt, outcome)


def case_scope_join_multiple_joiners_id_order(m: Any) -> dict[str, Any]:
    """Joiners of one scope are woken in joiner task-id order."""
    order: list[str] = []

    def child():
        yield m.sleep(0.01)
        return 5

    def joiner(label: str, delay: float):
        yield m.sleep(delay)
        values = yield scope.join()
        order.append(label)
        return (label, values)

    def main(rt: Any):
        nonlocal scope
        scope = rt.create_scope("work")
        scope.submit(child, name="child")
        outer = rt.create_scope("joiners")
        outer.submit(joiner, "j2", 0.001, name="j2")
        outer.submit(joiner, "j3", 0.0, name="j3")
        outer.submit(joiner, "j4", 0.002, name="j4")
        return (yield outer.join())

    scope = None
    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": [("j2", [5]), ("j3", [5]), ("j4", [5])],
    }, outcome
    assert order == ["j2", "j3", "j4"], order
    return observe(rt, outcome)


def case_deadlock_and_recovery(m: Any) -> dict[str, Any]:
    """DeadlockError lists blocked tasks; cancelling them allows recovery."""
    channel = m.Channel()
    handles: list[Any] = []

    def blocked_recv():
        yield channel.recv()

    def blocked_join():
        yield m.join(handles[0])

    def main(rt: Any):
        yield m.check_cancelled()
        return "not-used"

    rt = m.Runtime()
    handles.append(rt.submit(blocked_recv, name="recv"))
    handles.append(rt.submit(blocked_join, name="join"))
    rt.submit(main, rt, name="root")
    first: Any
    try:
        rt.run_until_idle()
        first = "no-error"
    except m.DeadlockError as exc:
        first = (type(exc).__name__, list(exc.pending), str(exc))
    assert first == (
        "DeadlockError",
        [1, 2],
        "deadlock: 2 task(s) blocked: t1, t2",
    ), first
    statuses_before = [handle.status.value for handle in handles]
    assert statuses_before == ["running", "running"], statuses_before
    assert handles[1].cancel() is True
    try:
        rt.run_until_idle()
        second: Any = "no-error"
    except m.DeadlockError as exc:
        second = list(exc.pending)
    assert second == [1], second
    assert handles[1].status.value == "cancelled", handles[1].status
    assert handles[0].status.value == "running", handles[0].status
    assert handles[0].cancel() is True
    rt.run_until_idle()
    assert handles[0].status.value == "cancelled", handles[0].status
    obs = observe(rt, {"ok": True, "value": {"first": first, "statuses": statuses_before}})
    assert obs["stats"]["tasks_cancelled"] == 2
    assert obs["stats"]["tasks_completed"] == 1
    return obs


def case_invalid_usage(m: Any) -> dict[str, Any]:
    """Invalid API usage raises the documented error types and messages."""
    messages: dict[str, str] = {}

    def self_join():
        try:
            yield m.join(m.current_task())
        except m.InvalidStateError as exc:
            return str(exc)
        return "unexpected"

    def bad_yield():
        try:
            yield 123
        except m.InvalidStateError as exc:
            messages["bad_yield"] = str(exc)
            return "caught"
        return "unexpected"

    def nested_run(rt: Any):
        yield m.check_cancelled()
        try:
            rt.run(self_join)
        except m.InvalidStateError as exc:
            messages["nested_run"] = str(exc)
            return "caught"
        return "unexpected"

    def not_a_generator():
        return 5

    def raising_setup():
        yield m.check_cancelled()
        raise RuntimeError("setup")

    rt = m.Runtime()
    assert rt.run(self_join, name="self-join") == "join() cannot target the current task"
    assert rt.run(bad_yield, name="bad-yield") == "caught"
    assert rt.run(nested_run, rt, name="nested") == "caught"
    assert messages["bad_yield"] == "unsupported request: int", messages
    assert messages["nested_run"] == "runtime is already running", messages

    plain = rt.submit(not_a_generator, name="plain")
    raiser = rt.submit(raising_setup, name="raiser")
    pending = rt.submit(self_join, name="pending")
    try:
        pending.result()
    except m.TaskNotDone as exc:
        messages["not_done"] = str(exc)
    rt.run_until_idle()
    assert plain.status.value == "failed"
    assert type(plain.exception()).__name__ == "InvalidStateError"
    assert str(plain.exception()) == "task function must return a generator"
    assert raiser.status.value == "failed"
    assert type(raiser.exception()).__name__ == "RuntimeError"
    assert pending.status.value == "succeeded"

    for label, action in (
        ("sleep_negative", lambda: m.sleep(-1)),
        ("sleep_nan", lambda: m.sleep(float("nan"))),
        ("sleep_bool", lambda: m.sleep(True)),
        ("channel_negative", lambda: m.Channel(-1)),
        ("channel_bool", lambda: m.Channel(True)),
        ("join_bad", lambda: m.join("x")),
        ("config_bad", lambda: m.Runtime(config="x")),
    ):
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - recorded for comparison
            messages[label] = f"{type(exc).__name__}: {exc}"
        else:
            messages[label] = "no-error"
    assert messages["sleep_negative"] == (
        "ValueError: sleep seconds must be a finite non-negative number"
    ), messages
    assert messages["channel_negative"] == (
        "ValueError: channel capacity must be a non-negative integer"
    ), messages
    assert messages["join_bad"] == "TypeError: join() expects a TaskHandle", messages
    assert messages["config_bad"] == "TypeError: config must be a RuntimeConfig or None", messages
    assert messages["sleep_bool"].startswith("ValueError"), messages
    assert messages["channel_bool"].startswith("ValueError"), messages

    # Cross-runtime handles, channels and scopes are rejected.
    other = m.Runtime()
    other_handle = other.submit(self_join, name="other")

    def cross_join():
        try:
            yield m.join(other_handle)
        except m.InvalidStateError as exc:
            return ("cross-join", str(exc))
        return ("cross-join", "unexpected")

    def cross_channel():
        try:
            yield foreign.send(1)
        except m.InvalidStateError as exc:
            return ("cross-channel", str(exc))
        return ("cross-channel", "unexpected")

    foreign = m.Channel()
    foreign_runtime = m.Runtime()

    def bind_foreign():
        yield foreign.send(1)

    foreign_runtime.run(bind_foreign, name="bind")
    assert foreign.id == 1 and foreign._runtime is foreign_runtime  # noqa: SLF001

    def use_foreign():
        try:
            yield foreign.recv()
        except m.InvalidStateError as exc:
            return ("cross-channel", str(exc))
        return ("cross-channel", "unexpected")

    obs_result = {
        "cross_join": rt.run(cross_join, name="cross-join"),
        "cross_channel": rt.run(use_foreign, name="cross-channel"),
    }
    assert obs_result["cross_join"] == (
        "cross-join",
        "task belongs to another runtime",
    ), obs_result
    assert obs_result["cross_channel"] == (
        "cross-channel",
        "channel belongs to another runtime",
    ), obs_result
    return observe(rt, {"ok": True, "value": {"messages": messages, "cross": obs_result}})


def case_stats_counters(m: Any) -> dict[str, Any]:
    """All RuntimeStats counters are exact after a mixed scenario."""
    channel = m.Channel()

    def worker(index: int):
        yield m.sleep(0.001 * (index + 1))
        yield channel.send(index)
        return index

    def failer():
        yield m.sleep(0.002)
        raise KeyError("nope")

    def sleeper():
        yield m.sleep(0.5)
        return "late"

    def main(rt: Any):
        scope = rt.create_scope("work")
        for index in range(3):
            scope.submit(worker, index, name=f"w{index}")
        scope.submit(failer, name="failer")
        scope.submit(sleeper, name="sleeper")
        yield m.sleep(0.01)
        for _ in range(2):
            yield channel.recv()
        try:
            yield scope.join()
        except m.ScopeFailed as exc:
            return exc.cancelled, len(exc.errors)

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": (2, 1)}, outcome
    obs = observe(rt, outcome)
    stats = obs["stats"]
    assert stats["tasks_submitted"] == 6, stats
    assert stats["tasks_completed"] == 3, stats
    assert stats["tasks_failed"] == 1, stats
    assert stats["tasks_cancelled"] == 2, stats
    assert stats["timers_scheduled"] == 6, stats
    assert stats["messages_sent"] == 2, stats
    assert stats["messages_received"] == 2, stats
    assert stats["timers_fired"] == 4, stats
    assert obs["now_us"] == 10000, obs["now_us"]
    return obs


def case_runtime_reuse_and_default_names(m: Any) -> dict[str, Any]:
    """A runtime can be reused; default task/scope names follow the id."""
    observed: dict[str, Any] = {}

    def child():
        yield m.check_cancelled()
        return 1

    def first(rt: Any):
        handle = rt.submit(child)
        return (yield m.join(handle))

    def second(rt: Any):
        scope = rt.create_scope()
        scope.submit(child)
        try:
            yield scope.join()
        except m.ScopeFailed:
            pass
        return "done"

    def failing_scope(rt: Any):
        scope = rt.create_scope()
        scope.submit(broken)
        try:
            yield scope.join()
        except m.ScopeFailed as exc:
            return exc.scope, str(exc)

    def broken():
        yield m.check_cancelled()
        raise ValueError("bad")

    rt = m.Runtime()
    assert rt.run(first, rt, name="main") == 1
    assert rt.run(second, rt, name="second") == "done"
    observed["failing_scope"] = rt.run(failing_scope, rt, name="third")
    observed["trace"] = list(rt.trace())
    observed["stats"] = dict(vars(rt.stats()))
    assert observed["failing_scope"] == (
        "scope-2",
        "scope scope-2 failed: 1 error(s), 0 cancelled",
    ), observed["failing_scope"]
    assert observed["trace"][0] == "000000000 000001 task.start t1 main", observed["trace"][0]
    assert any("task.start t2 task-2" in line for line in observed["trace"])
    assert any("task.start t3 second" in line for line in observed["trace"])
    assert any("task.start t4 task-4" in line for line in observed["trace"])
    assert observed["stats"]["tasks_submitted"] == 6, observed["stats"]
    assert observed["stats"]["tasks_completed"] == 5, observed["stats"]
    assert observed["stats"]["tasks_failed"] == 1, observed["stats"]
    obs = observe(rt, {"ok": True, "value": observed})
    return obs


def case_channel_ids_and_unbound_close(m: Any) -> dict[str, Any]:
    """Channel ids follow first use; closing an unbound channel records no event."""
    first = m.Channel()
    second = m.Channel()

    def user():
        yield first.send("a")
        yield second.send("b")
        yield first.recv()
        yield second.recv()
        return "ok"

    rt = m.Runtime()
    value = rt.run(user, name="main")
    assert value == "ok"
    assert first.id == 1 and second.id == 2, (first.id, second.id)
    trace = rt.trace()
    assert any("ch.send t1 c1" in line for line in trace), trace
    assert any("ch.send t1 c2" in line for line in trace), trace

    unbound = m.Channel()
    unbound.close()
    assert unbound.closed is True
    before = len(rt.trace())

    def late():
        yield unbound.send(1)

    rt2 = m.Runtime()
    handle = rt2.submit(late, name="late")
    rt2.run_until_idle()
    assert handle.status.value == "failed"
    assert type(handle.exception()).__name__ == "ChannelClosed"
    assert len(rt.trace()) == before
    return {
        "first_run": {"value": value, "trace": trace, "stats": dict(vars(rt.stats()))},
        "second_run": observe(rt2, {"ok": True, "value": None}),
    }


# ---------------------------------------------------------------------------
# concurrency-semantics cases: cancellation, scopes, close, joins
# ---------------------------------------------------------------------------


def case_cancel_pending_before_run(m: Any) -> dict[str, Any]:
    """Cancelling a pending task marks it cancelled and never runs its body."""
    ran: list[str] = []

    def victim():
        ran.append("ran")
        return 1

    rt = m.Runtime()
    handle = rt.submit(victim, name="victim")
    assert handle.status.value == "pending"
    assert handle.cancel() is True
    assert handle.cancel() is False
    assert handle.status.value == "cancelled"
    rt.run_until_idle()
    assert ran == []
    assert handle.cancel() is False
    try:
        handle.result()
    except m.Cancelled as exc:
        error = exc_info(exc)
    else:
        error = {"type": "none"}
    assert error == {
        "type": "Cancelled",
        "msg": "task t1 cancelled",
        "task": 1,
        "task_name": "victim",
    }, error
    assert handle.exception() is not None
    obs = observe(rt, {"ok": True, "value": {"error": error}})
    assert obs["stats"]["tasks_cancelled"] == 1
    assert obs["stats"]["tasks_completed"] == 0
    assert not any("task.start" in line for line in obs["trace"])
    return obs


def case_cancel_blocked_sleep(m: Any) -> dict[str, Any]:
    """Cancelling a sleeping task wakes it immediately and suppresses its timer."""
    events: list[str] = []

    def victim():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            events.append("victim-cancelled")
            raise
        return "slept"

    def main(rt: Any):
        handle = rt.submit(victim, name="victim")
        yield m.sleep(0.001)
        assert handle.cancel() is True
        yield m.sleep(0.001)
        return handle.status.value, rt.now_us

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ("cancelled", 2000)}, outcome
    assert events == ["victim-cancelled"], events
    obs = observe(rt, outcome)
    assert not any("timer.fire t2" in line for line in obs["trace"])
    assert obs["stats"]["timers_scheduled"] == 3
    assert obs["stats"]["timers_fired"] == 2
    return obs


def case_cancel_blocked_recv_removes_waiter(m: Any) -> dict[str, Any]:
    """A cancelled receiver leaves the waiter queue; the next receiver gets the item."""
    channel = m.Channel()
    got: list[tuple[str, int]] = []

    def receiver(label: str):
        item = yield channel.recv()
        got.append((label, item))
        return (label, item)

    def sender():
        yield m.sleep(0.01)
        yield channel.send(42)
        return "sent"

    def main(rt: Any):
        first = rt.submit(receiver, "first", name="first")
        second = rt.submit(receiver, "second", name="second")
        rt.submit(sender, name="sender")
        yield m.sleep(0.001)
        assert first.cancel() is True
        yield m.join(second)
        try:
            yield m.join(first)
        except m.Cancelled:
            pass
        return first.status.value, second.status.value, got

    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": ("cancelled", "succeeded", [("second", 42)]),
    }, outcome
    assert got == [("second", 42)], got
    obs = observe(rt, outcome)
    assert obs["stats"]["messages_sent"] == 1
    assert obs["stats"]["messages_received"] == 1
    return obs


def case_cancel_blocked_send(m: Any) -> dict[str, Any]:
    """A cancelled sender leaves the sender queue and its item is never sent."""
    channel = m.Channel(capacity=1)

    def sender(label: str, value: int):
        yield channel.send(value)
        return (label, "sent")

    def main(rt: Any):
        first = rt.submit(sender, "first", 1, name="first")
        second = rt.submit(sender, "second", 2, name="second")
        third = rt.submit(sender, "third", 3, name="third")
        yield m.sleep(0.001)
        assert second.cancel() is True
        assert third.cancel() is True
        item = yield channel.recv()
        yield m.sleep(0)
        return first.status.value, second.status.value, third.status.value, item, channel.qsize

    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": ("succeeded", "cancelled", "cancelled", 1, 0),
    }, outcome
    obs = observe(rt, outcome)
    assert obs["stats"]["messages_sent"] == 1
    assert obs["stats"]["messages_received"] == 1
    assert obs["stats"]["tasks_cancelled"] == 2
    return obs


def case_cancel_self_checkpoint(m: Any) -> dict[str, Any]:
    """A task that cancels itself receives Cancelled at its next checkpoint."""
    seen: list[str] = []

    def self_cancel():
        handle = m.current_task()
        assert handle is not None
        assert handle.cancel() is True
        try:
            yield m.check_cancelled()
        except m.Cancelled:
            seen.append("caught")
            raise
        return "unexpected"

    def main(rt: Any):
        handle = rt.submit(self_cancel, name="self")
        try:
            yield m.join(handle)
        except m.Cancelled:
            return handle.status.value, rt.now_us

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ("cancelled", 0)}, outcome
    assert seen == ["caught"], seen
    obs = observe(rt, outcome)
    assert any("task.cancel t2" in line for line in obs["trace"])
    return obs


def case_cancel_join_waiter(m: Any) -> dict[str, Any]:
    """Cancelling a task blocked in join() wakes it without cancelling the target."""
    target_events: list[str] = []

    def target():
        yield m.sleep(0.01)
        target_events.append("target-done")
        return 9

    def main(rt: Any):
        target_handle = rt.submit(target, name="target")
        joiner = rt.submit(join_it, target_handle, name="joiner")
        yield m.sleep(0.001)
        assert joiner.cancel() is True
        value = yield m.join(target_handle)
        return value, joiner.status.value, rt.now_us

    def join_it(handle: Any):
        yield m.join(handle)
        return "joined"

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": (9, "cancelled", 10000)}, outcome
    assert target_events == ["target-done"], target_events
    obs = observe(rt, outcome)
    assert obs["stats"]["tasks_cancelled"] == 1
    assert obs["stats"]["tasks_completed"] == 2
    return obs


def case_cancel_scope_join_waiter(m: Any) -> dict[str, Any]:
    """Cancelling a task blocked in scope.join() cancels the scope it owns."""
    side: list[str] = []

    def child():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append("child-cancelled")
            raise

    def owner(rt: Any):
        inner = rt.create_scope("inner")
        inner.submit(child, name="child")
        yield inner.join()
        return "unexpected"

    def main(rt: Any):
        owner_handle = rt.submit(owner, rt, name="owner")
        yield m.sleep(0.001)
        assert owner_handle.cancel() is True
        try:
            yield m.join(owner_handle)
        except m.Cancelled:
            pass
        return owner_handle.status.value, rt.now_us

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ("cancelled", 1000)}, outcome
    assert side == ["child-cancelled"], side
    obs = observe(rt, outcome)
    trace = obs["trace"]
    assert any("scope.cancel s1" in line for line in trace), trace
    assert any("task.cancel t3" in line for line in trace), trace
    assert obs["stats"]["tasks_cancelled"] == 2
    return obs


def case_cancel_caught_return_and_reraise(m: Any) -> dict[str, Any]:
    """A task that swallows Cancelled and returns is completed; re-raising cancels it."""
    side: list[str] = []

    def swallower():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append("swallow")
            return "swallowed"
        return "slept"

    def reraiser():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append("reraise")
            raise

    def main(rt: Any):
        first = rt.submit(swallower, name="swallower")
        second = rt.submit(reraiser, name="reraiser")
        yield m.sleep(0.001)
        first.cancel()
        second.cancel()
        yield m.sleep(0.001)
        return first.status.value, second.status.value, first.result()

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ("succeeded", "cancelled", "swallowed")}, outcome
    assert sorted(side) == ["reraise", "swallow"], side
    obs = observe(rt, outcome)
    assert obs["stats"]["tasks_completed"] == 2
    assert obs["stats"]["tasks_cancelled"] == 1
    assert any("task.finish t2 ok" in line for line in obs["trace"])
    return obs


def case_cancel_pending_with_joiners(m: Any) -> dict[str, Any]:
    """Cancelling a pending task wakes its joiners with Cancelled."""
    outcomes: list[str] = []

    def target():
        yield m.sleep(0.01)
        return "value"

    def joiner(handle: Any):
        try:
            yield m.join(handle)
        except m.Cancelled:
            outcomes.append("joiner-cancelled")
            return "cancelled"
        outcomes.append("joiner-joined")
        return "joined"

    rt = m.Runtime()
    target_handle = rt.submit(target, name="target")
    joiner_handle = rt.submit(joiner, target_handle, name="joiner")
    assert target_handle.cancel() is True
    rt.run_until_idle()
    assert outcomes == ["joiner-cancelled"], outcomes
    assert target_handle.status.value == "cancelled"
    assert joiner_handle.status.value == "succeeded"
    obs = observe(rt, {"ok": True, "value": outcomes})
    assert obs["stats"]["tasks_cancelled"] == 1
    return obs


def case_scope_fail_fast(m: Any) -> dict[str, Any]:
    """A failing child cancels pending and blocked siblings; ScopeFailed reports both."""
    side: list[str] = []

    def failing():
        yield m.yield_now()
        raise ValueError("boom")

    def sleeper(label: str):
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append(label + "-cancelled")
            raise
        side.append(label + "-done")
        return label

    def main(rt: Any):
        scope = rt.create_scope("work")
        scope.submit(failing, name="failing")
        scope.submit(sleeper, "s1", name="s1")
        scope.submit(sleeper, "s2", name="s2")
        scope.submit(sleeper, "s3", name="s3")
        try:
            yield scope.join()
        except m.ScopeFailed as exc:
            return exc.cancelled, exc.errors, exc.scope, scope.failed, scope.cancelled

    rt, outcome = run_main(m, main)
    assert outcome["ok"] is True, outcome
    value = outcome["value"]
    assert value[0] == 3, value
    assert [(type(error).__name__, str(error)) for error in value[1]] == [("ValueError", "boom")]
    assert value[2] == "work" and value[3] is True and value[4] is True, value
    assert sorted(side) == ["s1-cancelled", "s2-cancelled", "s3-cancelled"], side
    obs = observe(rt, outcome)
    assert not any("timer.fire" in line for line in obs["trace"])
    assert obs["stats"]["tasks_cancelled"] == 3
    assert obs["stats"]["tasks_failed"] == 1
    return obs


def case_scope_explicit_cancel_and_closed(m: Any) -> dict[str, Any]:
    """scope.cancel() cancels children, join raises ScopeFailed and submit is refused."""
    events: list[str] = []

    def sleeper():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            events.append("cancelled")
            raise

    def main(rt: Any):
        scope = rt.create_scope("work")
        scope.submit(sleeper, name="s1")
        scope.submit(sleeper, name="s2")
        yield m.sleep(0.001)
        scope.cancel()
        scope.cancel()
        try:
            scope.submit(sleeper, name="late")
        except m.InvalidStateError as exc:
            refused = str(exc)
        else:
            refused = "not-refused"
        try:
            yield scope.join()
        except m.ScopeFailed as exc:
            return exc.errors, exc.cancelled, refused, scope.done, scope.failed, scope.cancelled

    rt, outcome = run_main(m, main)
    assert outcome == {
        "ok": True,
        "value": ((), 2, "scope s1 is closed", True, True, True),
    }, outcome
    assert events == ["cancelled", "cancelled"], events
    obs = observe(rt, outcome)
    assert sum(1 for line in obs["trace"] if "scope.cancel" in line) == 1
    assert not any("timer.fire t2" in line or "timer.fire t3" in line for line in obs["trace"])
    return obs


def case_owner_cancel_propagates_nested(m: Any) -> dict[str, Any]:
    """Cancelling a task cancels nested scopes it owns and all descendants."""
    side: list[str] = []

    def grandchild():
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append("grandchild")
            raise

    def parent(rt: Any):
        inner = rt.create_scope("inner")
        inner.submit(grandchild, name="grandchild")
        try:
            yield inner.join()
        except m.Cancelled:
            side.append("parent")
            raise

    def main(rt: Any):
        outer = rt.create_scope("outer")
        parent_handle = outer.submit(parent, rt, name="parent")
        yield m.sleep(0.001)
        assert parent_handle.cancel() is True
        try:
            yield m.join(parent_handle)
        except m.Cancelled:
            pass
        try:
            yield outer.join()
        except m.ScopeFailed as exc:
            return parent_handle.status.value, exc.cancelled, exc.errors

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": ("cancelled", 1, ())}, outcome
    assert sorted(side) == ["grandchild", "parent"], side
    obs = observe(rt, outcome)
    trace = obs["trace"]
    assert any("scope.cancel s2" in line for line in trace), trace
    assert not any("scope.cancel s1" in line for line in trace), trace
    assert obs["stats"]["tasks_cancelled"] == 2
    return obs


def case_owner_exit_cancels_children(m: Any) -> dict[str, Any]:
    """A task that exits without joining cancels the scope it owns."""
    side: list[str] = []

    def child(label: str):
        try:
            yield m.sleep(0.05)
        except m.Cancelled:
            side.append(label + "-cancelled")
            raise
        side.append(label + "-done")
        return label

    def owner(rt: Any):
        scope = rt.create_scope("orphan")
        scope.submit(child, "a", name="a")
        scope.submit(child, "b", name="b")
        yield m.sleep(0.001)
        return "owner-done"

    def main(rt: Any):
        owner_handle = rt.submit(owner, rt, name="owner")
        yield m.join(owner_handle)
        return rt.stats().tasks_cancelled, rt.now_us

    rt, outcome = run_main(m, main)
    assert outcome == {"ok": True, "value": (2, 1000)}, outcome
    assert sorted(side) == ["a-cancelled", "b-cancelled"], side
    obs = observe(rt, outcome)
    assert any("scope.cancel s1" in line for line in obs["trace"])
    return obs


CORE_CASES = [
    ("basic_scope_fanout", case_basic_scope_fanout),
    ("yield_round_robin", case_yield_round_robin),
    ("timer_deadlines", case_timer_deadlines),
    ("sleep_zero_ordering", case_sleep_zero_ordering),
    ("channel_unbounded_multi", case_channel_unbounded_multi),
    ("channel_bounded_backpressure", case_channel_bounded_backpressure),
    ("channel_close_drain", case_channel_close_drain),
    ("channel_waiter_fifo", case_channel_waiter_fifo),
    ("join_and_exception", case_join_and_exception),
    ("join_multiple_joiners_id_order", case_join_multiple_joiners_id_order),
    ("scope_join_multiple_joiners_id_order", case_scope_join_multiple_joiners_id_order),
    ("deadlock_and_recovery", case_deadlock_and_recovery),
    ("invalid_usage", case_invalid_usage),
    ("stats_counters", case_stats_counters),
    ("runtime_reuse_and_default_names", case_runtime_reuse_and_default_names),
    ("channel_ids_and_unbound_close", case_channel_ids_and_unbound_close),
]

CONCURRENCY_CASES = [
    ("cancel_pending_before_run", case_cancel_pending_before_run),
    ("cancel_blocked_sleep", case_cancel_blocked_sleep),
    ("cancel_blocked_recv_removes_waiter", case_cancel_blocked_recv_removes_waiter),
    ("cancel_blocked_send", case_cancel_blocked_send),
    ("cancel_self_checkpoint", case_cancel_self_checkpoint),
    ("cancel_join_waiter", case_cancel_join_waiter),
    ("cancel_scope_join_waiter", case_cancel_scope_join_waiter),
    ("cancel_caught_return_and_reraise", case_cancel_caught_return_and_reraise),
    ("cancel_pending_with_joiners", case_cancel_pending_with_joiners),
    ("scope_fail_fast", case_scope_fail_fast),
    ("scope_explicit_cancel_and_closed", case_scope_explicit_cancel_and_closed),
    ("owner_cancel_propagates_nested", case_owner_cancel_propagates_nested),
    ("owner_exit_cancels_children", case_owner_exit_cancels_children),
]
