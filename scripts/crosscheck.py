#!/usr/bin/env python
"""Differential cross-check: unmodified starter vs reference solution.

Generates deterministic random scenarios (scheduling, channels, cancellation,
nested scopes, deadlock recovery), runs each scenario against both the starter
oracle and the reference solution, and requires identical observations: return
value or exception, full canonical trace, stats, virtual time and task statuses.

Usage (from the repository root)::

    python scripts/crosscheck.py [--seeds 40]
"""

from __future__ import annotations

import argparse
import importlib.util
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
SOLUTION = ROOT / "harbor" / "solution"
VERIFIER = ROOT / "harbor" / "tests" / "verifier"


def load_modules():
    """Load the reference solution as ``loom`` and the starter as ``baseline_loom``."""
    work = Path(tempfile.mkdtemp(prefix="loom-crosscheck-"))
    ref_dir = work / "ref"
    shutil.copytree(SOLUTION / "loom", ref_dir / "loom")
    sys.path.insert(0, str(ref_dir))
    import loom  # type: ignore

    base_src = VERIFIER / "baseline_loom"
    if not base_src.is_dir():
        base_src = STARTER / "loom"
    base_dir = work / "base"
    shutil.copytree(base_src, base_dir / "baseline_loom")
    spec = importlib.util.spec_from_file_location(
        "baseline_loom",
        base_dir / "baseline_loom" / "__init__.py",
        submodule_search_locations=[str(base_dir / "baseline_loom")],
    )
    baseline = importlib.util.module_from_spec(spec)
    sys.modules["baseline_loom"] = baseline
    spec.loader.exec_module(baseline)
    return loom, baseline, work


def exc_info(exc: BaseException) -> dict:
    info = {"type": type(exc).__name__, "msg": str(exc)}
    name = type(exc).__name__
    if name == "ScopeFailed":
        info["errors"] = [(type(item).__name__, str(item)) for item in exc.errors]
        info["cancelled"] = exc.cancelled
        info["scope"] = exc.scope
    elif name == "DeadlockError":
        info["pending"] = list(exc.pending)
    return info


def norm(value):
    if isinstance(value, BaseException):
        return exc_info(value)
    if isinstance(value, dict):
        return {str(key): norm(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [norm(item) for item in value]
    return value


def scn_sched(m, rng):
    n = rng.randint(2, 12)
    fail_at = rng.choice([None, None, rng.randrange(n)])
    side: list[str] = []
    plans = []
    for _ in range(n):
        steps = []
        for _step in range(rng.randint(1, 4)):
            kind = rng.choice(["yield", "sleep0", "sleep1", "sleep2", "sleep3", "check"])
            delay = {"sleep0": 0.0, "sleep1": 0.001, "sleep2": 0.002, "sleep3": 0.003}.get(
                kind, 0.0
            )
            steps.append((kind, delay))
        plans.append(steps)

    def child(index: int):
        for step, (kind, delay) in enumerate(plans[index]):
            if kind == "yield":
                yield m.yield_now()
            elif kind == "check":
                yield m.check_cancelled()
            else:
                yield m.sleep(delay)
            side.append(f"{index}:{step}")
        if fail_at == index:
            raise ValueError(f"fail-{index}")
        return index * 10

    def main(rt):
        scope = rt.create_scope("sched")
        for i in range(n):
            scope.submit(child, i, name=f"c{i}")
        try:
            results = yield scope.join()
            outcome = ("ok", results)
        except m.ScopeFailed as exc:
            outcome = ("failed", exc.cancelled, [(type(e).__name__, str(e)) for e in exc.errors])
        return outcome, list(side), rt.now_us

    rt = m.Runtime()
    value = rt.run(main, rt, name="main")
    return {
        "value": norm(value),
        "trace": list(rt.trace()),
        "stats": dict(vars(rt.stats())),
        "now": rt.now_us,
    }


def scn_channels(m, rng):
    capacity = rng.choice([0, 1, 2, 3])
    producers = rng.randint(1, 4)
    messages = rng.randint(1, 5)
    consumers = rng.randint(1, 4)
    close_after = rng.choice([0.001, 0.002, 0.003])
    received: list[int] = []
    send_sleeps = [
        [rng.choice([0, 0.0005, 0.001]) for _ in range(messages)] for _ in range(producers)
    ]

    def producer(pid: int):
        for i in range(messages):
            try:
                yield m.sleep(send_sleeps[pid][i])
                yield ch.send(pid * 100 + i)
            except m.ChannelClosed:
                return ("producer-closed", pid)
        return ("producer-done", pid)

    def consumer(cid: int):
        total = 0
        try:
            while True:
                total += yield ch.recv()
        except m.ChannelClosed:
            received.append(cid * 10000 + total)
            return ("consumer-done", cid, total)

    def closer():
        yield m.sleep(close_after)
        ch.close()
        return "closed"

    def main(rt):
        scope = rt.create_scope("ch")
        for pid in range(producers):
            scope.submit(producer, pid, name=f"p{pid}")
        for cid in range(consumers):
            scope.submit(consumer, cid, name=f"k{cid}")
        scope.submit(closer, name="closer")
        try:
            results = yield scope.join()
            outcome = ("ok", results)
        except m.ScopeFailed as exc:
            outcome = ("failed", exc.cancelled, [(type(e).__name__, str(e)) for e in exc.errors])
        return outcome, sorted(received), rt.now_us

    ch = m.Channel(capacity=capacity)
    rt = m.Runtime()
    value = rt.run(main, rt, name="main")
    return {
        "value": norm(value),
        "trace": list(rt.trace()),
        "stats": dict(vars(rt.stats())),
        "now": rt.now_us,
    }


def scn_cancel(m, rng):
    n = rng.randint(2, 8)
    mode = rng.choice(["cancel-handle", "cancel-scope"])
    side: list[str] = []
    handles: list = []
    kinds = [rng.random() < 0.5 for _ in range(n)]
    delays = [rng.choice([0.001, 0.002, 0.05]) for _ in range(n)]
    target_index = rng.randrange(n)

    def sleeper(index: int):
        try:
            yield m.sleep(delays[index])
            side.append(f"s{index}")
            return index
        except m.Cancelled:
            side.append(f"c{index}")
            raise

    def recver(index: int):
        try:
            yield ch.recv()
            side.append(f"r{index}")
            return index
        except m.Cancelled:
            side.append(f"rc{index}")
            raise

    def canceller():
        yield m.sleep(0.001)
        if mode == "cancel-handle":
            handles[target_index].cancel()
        else:
            scope.cancel()
        return "cancelled"

    def main(rt):
        nonlocal scope
        scope = rt.create_scope("cancel")
        for i in range(n):
            if kinds[i]:
                handles.append(scope.submit(sleeper, i, name=f"s{i}"))
            else:
                handles.append(scope.submit(recver, i, name=f"r{i}"))
        scope.submit(canceller, name="canceller")
        try:
            results = yield scope.join()
            outcome = ("ok", results)
        except m.ScopeFailed as exc:
            outcome = ("failed", exc.cancelled, [(type(e).__name__, str(e)) for e in exc.errors])
        return outcome, sorted(side), rt.now_us

    ch = m.Channel()
    scope = None
    rt = m.Runtime()
    value = rt.run(main, rt, name="main")
    return {
        "value": norm(value),
        "trace": list(rt.trace()),
        "stats": dict(vars(rt.stats())),
        "now": rt.now_us,
    }


def scn_nested(m, rng):
    inner_fail = rng.random() < 0.6
    side: list[str] = []
    delays = [rng.choice([0.001, 0.002, 0.05]) for _ in range(10)]

    def leaf(index: int):
        yield m.sleep(delays[index])
        side.append(f"leaf{index}")
        return index

    def bad_leaf():
        yield m.yield_now()
        raise KeyError("inner-boom")

    def mid(rt):
        inner = rt.create_scope("inner")
        inner.submit(leaf, 0, name="leaf0")
        inner.submit(leaf, 1, name="leaf1")
        if inner_fail:
            inner.submit(bad_leaf, name="bad")
        try:
            values = yield inner.join()
            return ("inner-ok", values)
        except m.ScopeFailed as exc:
            return ("inner-failed", exc.cancelled, [type(e).__name__ for e in exc.errors])

    def main(rt):
        outer = rt.create_scope("outer")
        outer.submit(mid, rt, name="mid")
        outer.submit(leaf, 9, name="leaf9")
        try:
            values = yield outer.join()
            return ("ok", values)
        except m.ScopeFailed as exc:
            return ("failed", exc.cancelled, [type(e).__name__ for e in exc.errors])

    rt = m.Runtime()
    value = rt.run(main, rt, name="main")
    return {
        "value": norm(value),
        "side": sorted(side),
        "trace": list(rt.trace()),
        "stats": dict(vars(rt.stats())),
        "now": rt.now_us,
    }


def scn_deadlock(m, rng):
    ch = m.Channel()
    handles: list = []

    def blocked():
        yield ch.recv()

    def blocked2():
        yield ch.send(1)

    rt = m.Runtime()
    handles.append(rt.submit(blocked, name="b1"))
    handles.append(rt.submit(blocked2, name="b2"))
    try:
        rt.run_until_idle()
        first: object = "no-error"
    except m.DeadlockError as exc:
        first = ("deadlock", list(exc.pending), str(exc))
    handles[0].cancel()
    rt.run_until_idle()
    return {
        "first": norm(first),
        "statuses": [h.status.value for h in handles],
        "trace": list(rt.trace()),
        "stats": dict(vars(rt.stats())),
        "now": rt.now_us,
    }


SCENARIOS = {
    "sched": scn_sched,
    "channels": scn_channels,
    "cancel": scn_cancel,
    "nested": scn_nested,
    "deadlock": scn_deadlock,
}


def run_scenario(mod, scenario, seed: int) -> dict:
    rng = random.Random(seed * 7919 + len(scenario.__name__))
    try:
        return {"ok": True, "value": scenario(mod, rng)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": exc_info(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description="LOOM starter-vs-reference cross-check")
    parser.add_argument("--seeds", type=int, default=40)
    args = parser.parse_args()
    loom, baseline, work = load_modules()
    failures = 0
    total = 0
    lines: list[str] = []
    try:
        for name, scenario in SCENARIOS.items():
            for seed in range(args.seeds):
                total += 1
                base_out = run_scenario(baseline, scenario, seed)
                ref_out = run_scenario(loom, scenario, seed)
                if base_out != ref_out:
                    failures += 1
                    if failures <= 3:
                        lines.append(f"MISMATCH {name} seed={seed}")
                        for key in sorted(set(base_out) | set(ref_out)):
                            if base_out.get(key) != ref_out.get(key):
                                lines.append(f"  key {key}")
                                lines.append(f"    base: {str(base_out.get(key))[:300]}")
                                lines.append(f"    ref : {str(ref_out.get(key))[:300]}")
        print(f"scenarios: {total} ({args.seeds} seeds x {len(SCENARIOS)} families)")
        print(f"mismatches: {failures}")
        for line in lines:
            print(line)
        if failures:
            print("CROSSCHECK: FAILED")
            return 1
        print("CROSSCHECK: OK")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
