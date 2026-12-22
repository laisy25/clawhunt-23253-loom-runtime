"""Deterministic synthetic workloads for the LOOM benchmark (public; protected).

Each phase builds its own ``Runtime`` and returns an observation dictionary
(result, expected value, stats, virtual time, trace digest and trace length).
The hidden acceptance suite uses the same phases with different seeds and
larger sizes; the public sizes here are scaled down so the benchmark runs in a
few seconds even on the slow starter.

Phases
------
fanout    many tiny tasks that yield repeatedly (ready-queue pressure)
timers    many sleepers with distinct and tied deadlines (timer pressure)
channels  producers/consumers on a small bounded channel (waiter pressure)
scopes    groups whose first child fails and cancels its siblings (scope pressure)
cancel    a large scope cancelled while its children are blocked (cancel pressure)
"""

from __future__ import annotations

from typing import Any

PHASES = ("fanout", "timers", "channels", "scopes", "cancel")


def _observation(rt: Any, result: Any, expected: Any, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "result": result,
        "expected": expected,
        "correct": result == expected,
        "stats": dict(vars(rt.stats())),
        "now_us": rt.now_us,
        "trace_digest": rt.trace_digest(),
        "trace_len": len(rt.trace()),
    }
    data.update(extra)
    return data


def run_fanout(mod: Any, seed: int, scale: float) -> dict[str, Any]:
    """Fan out ``n`` tasks that each yield three times, then sum their results."""
    n = max(40, int(1200 * scale)) + seed % 7
    yields = 3

    def worker(index: int):
        for _ in range(yields):
            yield mod.yield_now()
        return index

    def main(rt: Any):
        scope = rt.create_scope("fanout")
        for index in range(n):
            scope.submit(worker, index, name=f"f{index}")
        results = yield scope.join()
        return sum(results)

    rt = mod.Runtime()
    result = rt.run(main, rt, name="root")
    return _observation(rt, result, n * (n - 1) // 2, tasks=n)


def run_timers(mod: Any, seed: int, scale: float) -> dict[str, Any]:
    """Sleepers with 1 ms staggered deadlines, then one tied second deadline."""
    n = max(40, int(1000 * scale)) + seed % 5

    def worker(index: int):
        yield mod.sleep((index + 1) * 0.001)
        yield mod.sleep((n - index) * 0.001)
        return index

    def main(rt: Any):
        scope = rt.create_scope("timers")
        for index in range(n):
            scope.submit(worker, index, name=f"t{index}")
        results = yield scope.join()
        return sum(results)

    rt = mod.Runtime()
    result = rt.run(main, rt, name="root")
    return _observation(rt, result, n * (n - 1) // 2, tasks=n, expected_now_us=(n + 1) * 1000)


def run_channels(mod: Any, seed: int, scale: float) -> dict[str, Any]:
    """Producers and consumers sharing a bounded channel, closed after producers finish."""
    producers = max(8, int(80 * scale)) + seed % 3
    consumers = producers
    messages = 20
    capacity = 8
    channel = mod.Channel(capacity=capacity)

    def producer(index: int):
        base = index * messages
        for offset in range(messages):
            yield channel.send(base + offset)
        return messages

    def consumer():
        total = 0
        try:
            while True:
                total += yield channel.recv()
        except mod.ChannelClosed:
            return total

    def main(rt: Any):
        prod = rt.create_scope("prod")
        cons = rt.create_scope("cons")
        for index in range(producers):
            prod.submit(producer, index, name=f"p{index}")
        for index in range(consumers):
            cons.submit(consumer, name=f"c{index}")
        yield prod.join()
        channel.close()
        results = yield cons.join()
        return sum(results)

    rt = mod.Runtime()
    result = rt.run(main, rt, name="root")
    total_items = producers * messages
    expected = total_items * (total_items - 1) // 2
    return _observation(
        rt,
        result,
        expected,
        producers=producers,
        consumers=consumers,
        messages=total_items,
    )


def run_scopes(mod: Any, seed: int, scale: float) -> dict[str, Any]:
    """Groups whose first child fails and cancels its six sleeping siblings."""
    groups = max(10, int(100 * scale)) + seed % 5
    children = 6

    def failing(group: int):
        yield mod.yield_now()
        raise ValueError(f"boom-{group}")

    def sleeper():
        yield mod.sleep(0.01)
        return "slept"

    def main(rt: Any):
        errors = 0
        cancelled = 0
        for group in range(groups):
            scope = rt.create_scope(f"g{group}")
            scope.submit(failing, group, name=f"bad{group}")
            for index in range(children):
                scope.submit(sleeper, name=f"s{group}-{index}")
            try:
                yield scope.join()
            except mod.ScopeFailed as exc:
                errors += len(exc.errors)
                cancelled += exc.cancelled
        return errors, cancelled

    rt = mod.Runtime()
    result = rt.run(main, rt, name="root")
    return _observation(rt, result, (groups, groups * children), groups=groups, children=children)


def run_cancel(mod: Any, seed: int, scale: float) -> dict[str, Any]:
    """Cancel a scope full of sleeping and channel-blocked children."""
    sleepers = max(20, int(400 * scale)) + seed % 3
    waiters = sleepers
    channel = mod.Channel()

    def sleeper():
        yield mod.sleep(0.02)
        return "slept"

    def waiter():
        yield channel.recv()
        return "received"

    def main(rt: Any):
        scope = rt.create_scope("cancel")
        for index in range(sleepers):
            scope.submit(sleeper, name=f"s{index}")
        for index in range(waiters):
            scope.submit(waiter, name=f"w{index}")
        yield mod.sleep(0.001)
        scope.cancel()
        try:
            yield scope.join()
        except mod.ScopeFailed as exc:
            return exc.cancelled, len(exc.errors)
        return -1, -1

    rt = mod.Runtime()
    result = rt.run(main, rt, name="root")
    return _observation(rt, result, (sleepers + waiters, 0), sleepers=sleepers, waiters=waiters)


_RUNNERS = {
    "fanout": run_fanout,
    "timers": run_timers,
    "channels": run_channels,
    "scopes": run_scopes,
    "cancel": run_cancel,
}


def run_phase(mod: Any, phase: str, seed: int, scale: float = 1.0) -> dict[str, Any]:
    """Run one named phase and return its observation dictionary."""
    return _RUNNERS[phase](mod, seed, scale)


def run_all(mod: Any, seed: int, scale: float = 1.0) -> dict[str, dict[str, Any]]:
    """Run every phase in a fresh runtime and return phase -> observation."""
    return {phase: run_phase(mod, phase, seed, scale) for phase in PHASES}
