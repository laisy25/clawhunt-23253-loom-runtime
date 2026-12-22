#!/usr/bin/env python
"""Hidden verifier for the LOOM concurrent-runtime optimisation task.

Usage::

    python run_verifier.py --submission /app --out /logs/verifier/rubric.json \
        --reward-dir /logs/verifier

It checks, in order:

1. scope          protected files, allowed paths, import whitelist, forbidden calls
2. correctness    API contract + hidden core cases + public tests + timing outputs
3. concurrency    cancellation / scope / channel-close / join / deadlock cases
4. performance    five hidden timing phases, total speed-up and scaling
5. quality/style  AST-based code-quality and convention checks
6. test quality   tests/test_optimized.py passes and catches injected faults

The script always writes a result JSON and (optionally) reward.txt; it exits 0
when verification completed, regardless of the verdict.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

VERIFIER_DIR = Path(__file__).resolve().parent
if str(VERIFIER_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFIER_DIR))

import hidden_cases  # noqa: E402
import hidden_spec  # noqa: E402
import quality_check  # noqa: E402
import scope_check  # noqa: E402
import style_check  # noqa: E402
import workloads  # noqa: E402

OBS_KEYS = ("result", "expected", "correct", "stats", "now_us", "trace_digest", "trace_len")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _load_package(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, path / "__init__.py", submodule_search_locations=[str(path)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_submission(submission: Path) -> tuple[Any, str | None]:
    for name in [key for key in sys.modules if key == "loom" or key.startswith("loom.")]:
        del sys.modules[name]
    if str(submission) not in sys.path:
        sys.path.insert(0, str(submission))
    try:
        import loom  # type: ignore

        return loom, None
    except Exception as exc:  # noqa: BLE001 - reported in the result JSON
        return None, f"{type(exc).__name__}: {exc}"


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONPATH", None)
    return env


def _run_pytest(cwd: Path, args: list[str], timeout: int) -> tuple[int, str]:
    command = [
        sys.executable,
        "-m",
        "pytest",
        *args,
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:asyncio",
        "-p",
        "no:randomly",
        "-p",
        "no:xdist",
        "-p",
        "no:rerunfailures",
        "-p",
        "no:cov",
        "-o",
        "addopts=",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_subprocess_env(),
        )
        return completed.returncode, (completed.stdout or "") + (completed.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"
    except Exception as exc:  # pragma: no cover
        return 125, f"{type(exc).__name__}: {exc}"


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _observe(mod: Any, func: Any) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return func(mod), None
    except Exception as exc:  # noqa: BLE001 - reported as a case failure
        return None, f"{type(exc).__name__}: {exc}"


def _first_diff(base: dict[str, Any], solver: dict[str, Any]) -> str:
    for key in ("outcome", "stats", "now_us", "trace_len", "trace_digest", "trace"):
        if base.get(key) == solver.get(key):
            continue
        if key == "trace":
            base_trace = base.get("trace", [])
            solver_trace = solver.get("trace", [])
            for index, (left, right) in enumerate(zip(base_trace, solver_trace)):
                if left != right:
                    return f"trace line {index}: oracle={left!r} solver={right!r}"
            return f"trace length: oracle={len(base_trace)} solver={len(solver_trace)}"
        return f"{key}: oracle={str(base.get(key))[:160]!r} solver={str(solver.get(key))[:160]!r}"
    return "observations differ"


# ---------------------------------------------------------------------------
# API contract
# ---------------------------------------------------------------------------


def _api_checks(module: Any) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, fn: Any) -> None:
        try:
            ok, detail = fn()
            checks.append(
                {"name": name, "passed": bool(ok), "detail": "" if ok else str(detail)[:300]}
            )
        except Exception as exc:  # noqa: BLE001 - reported as a failed check
            checks.append(
                {"name": name, "passed": False, "detail": f"{type(exc).__name__}: {exc}"}
            )

    def exports() -> tuple[bool, str]:
        names = (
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
        )
        missing = [name for name in names if not hasattr(module, name)]
        if missing:
            return False, f"missing exports: {missing}"
        base = module.LoomError
        for name in (
            "Cancelled",
            "ChannelClosed",
            "ScopeFailed",
            "DeadlockError",
            "TaskNotDone",
            "InvalidStateError",
        ):
            if not issubclass(getattr(module, name), base):
                return False, f"{name} must inherit LoomError"
        return True, ""

    add("api:exports_and_hierarchy", exports)

    def config() -> tuple[bool, str]:
        config_obj = module.RuntimeConfig()
        if config_obj.trace is not True:
            return False, "RuntimeConfig().trace must default to True"
        try:
            config_obj.trace = False
        except Exception:  # noqa: BLE001 - expected frozen dataclass error
            pass
        else:
            return False, "RuntimeConfig must be immutable"
        try:
            module.Runtime(config=object())
        except TypeError:
            pass
        else:
            return False, "Runtime(config=object()) must raise TypeError"
        quiet = module.Runtime(module.RuntimeConfig(trace=False))
        if quiet.trace() != () or quiet.trace_digest() != hashlib.sha256(b"").hexdigest():
            return False, "trace=False must disable trace recording"
        return True, ""

    add("api:config_contract", config)

    def run_contract() -> tuple[bool, str]:
        def main(rt: Any):
            handle = module.current_task()
            if handle is None or handle.id != 1 or handle.name != "main":
                raise AssertionError("current_task() inside the root task is wrong")
            yield module.yield_now()
            return 42

        rt = module.Runtime()
        if rt.run(main, rt, name="main") != 42:
            return False, "Runtime.run did not return 42"
        if rt.stats().tasks_submitted != 1 or rt.stats().tasks_completed != 1:
            return False, f"unexpected stats {rt.stats()}"
        if rt.now_us != 0 or rt.now != 0.0:
            return False, "virtual time must stay 0"
        return True, ""

    add("api:run_and_current_task", run_contract)

    def handle_contract() -> tuple[bool, str]:
        def child():
            yield module.sleep(0.001)
            return 5

        rt = module.Runtime()
        handle = rt.submit(child, name="child")
        if handle.status is not module.TaskStatus.PENDING or handle.done:
            return False, "submitted task must start PENDING"
        if handle.id != 1 or handle.name != "child" or handle.scope is not None:
            return False, "handle id/name/scope mismatch"
        try:
            handle.result()
        except module.TaskNotDone as exc:
            if str(exc) != "task t1 is not done":
                return False, f"TaskNotDone message is {str(exc)!r}"
        else:
            return False, "result() on a pending task must raise TaskNotDone"
        rt.run_until_idle()
        if handle.status is not module.TaskStatus.SUCCEEDED or not handle.done:
            return False, f"status after run is {handle.status}"
        if handle.result() != 5 or handle.exception() is not None or handle.cancelled:
            return False, "succeeded handle accessors are wrong"
        return True, ""

    add("api:task_handle", handle_contract)

    def scope_contract() -> tuple[bool, str]:
        def child(value: int):
            yield module.check_cancelled()
            return value

        def main(rt: Any):
            scope = rt.create_scope("work")
            if scope.id != 1 or scope.name != "work" or scope.children != ():
                return "bad scope metadata"
            first = scope.submit(child, 1, name="a")
            second = scope.submit(child, 2, name="b")
            if tuple(scope.children) != (first, second):
                return "scope.children order mismatch"
            values = yield scope.join()
            if not (scope.done and not scope.failed and not scope.cancelled):
                return "scope flags wrong after success"
            try:
                scope.submit(child, 3)
            except module.InvalidStateError as exc:
                if str(exc) != "scope s1 is closed":
                    return f"closed-scope message is {str(exc)!r}"
            else:
                return "submit after scope completion must raise"
            return values

        rt = module.Runtime()
        if rt.run(main, rt, name="main") != [1, 2]:
            return False, "scope results mismatch"
        return True, ""

    add("api:scope", scope_contract)

    def channel_contract() -> tuple[bool, str]:
        channel = module.Channel(capacity=2)
        if channel.capacity != 2 or channel.qsize != 0 or channel.closed or channel.id is not None:
            return False, "fresh channel metadata is wrong"
        try:
            module.Channel(-1)
        except ValueError:
            pass
        else:
            return False, "Channel(-1) must raise ValueError"

        def main(rt: Any):
            yield channel.send("a")
            if channel.qsize != 1 or channel.id != 1:
                return "channel qsize/id wrong after send"
            item = yield channel.recv()
            channel.close()
            channel.close()
            return item, channel.closed, channel.qsize

        rt = module.Runtime()
        result = rt.run(main, rt, name="main")
        if result != ("a", True, 0):
            return False, f"channel result {result!r}"
        return True, ""

    add("api:channel", channel_contract)

    def errors_contract() -> tuple[bool, str]:
        cancelled = module.Cancelled(3, "x")
        if str(cancelled) != "task t3 cancelled" or cancelled.task != 3:
            return False, "Cancelled message/attrs wrong"
        closed = module.ChannelClosed(2)
        if str(closed) != "channel c2 closed" or closed.channel != 2:
            return False, "ChannelClosed message/attrs wrong"
        deadlock = module.DeadlockError((1, 4))
        if str(deadlock) != "deadlock: 2 task(s) blocked: t1, t4" or deadlock.pending != (1, 4):
            return False, "DeadlockError message/attrs wrong"
        not_done = module.TaskNotDone(7)
        if str(not_done) != "task t7 is not done" or not_done.task != 7:
            return False, "TaskNotDone message/attrs wrong"
        failed = module.ScopeFailed("work", (ValueError("boom"),), 2)
        if (
            str(failed) != "scope work failed: 1 error(s), 2 cancelled"
            or failed.cancelled != 2
            or failed.scope != "work"
            or len(failed.errors) != 1
        ):
            return False, "ScopeFailed message/attrs wrong"
        return True, ""

    add("api:error_messages", errors_contract)

    def trace_contract() -> tuple[bool, str]:
        def child():
            yield module.check_cancelled()
            return 1

        def main(rt: Any):
            handle = rt.submit(child, name="c")
            return (yield module.join(handle))

        rt = module.Runtime()
        rt.run(main, rt, name="main")
        trace = rt.trace()
        if not isinstance(trace, tuple) or len(trace) != 4:
            return False, f"trace shape is {type(trace).__name__} len={len(trace)}"
        expected = [
            "000000000 000001 task.start t1 main",
            "000000000 000002 task.start t2 c",
            "000000000 000003 task.finish t2 ok",
            "000000000 000004 task.finish t1 ok",
        ]
        if list(trace) != expected:
            return False, f"trace mismatch: {list(trace)!r}"
        digest = hashlib.sha256("\n".join(expected).encode("utf-8")).hexdigest()
        if rt.trace_digest() != digest:
            return False, "trace_digest mismatch"
        pattern = re.compile(
            r"^\d{9} \d{6} (task\.start|task\.finish|task\.cancel|timer\.fire|"
            r"ch\.send|ch\.recv|ch\.close|scope\.fail|scope\.cancel) \S"
        )
        for line in trace:
            if not pattern.match(line):
                return False, f"trace line has invalid format: {line!r}"
        return True, ""

    add("api:trace_format", trace_contract)

    def stats_contract() -> tuple[bool, str]:
        rt = module.Runtime()
        stats = rt.stats()
        if not isinstance(stats, module.RuntimeStats):
            return False, "stats() must return RuntimeStats"
        fields = (
            "tasks_submitted",
            "tasks_completed",
            "tasks_failed",
            "tasks_cancelled",
            "timers_scheduled",
            "timers_fired",
            "messages_sent",
            "messages_received",
            "scheduler_steps",
        )
        for field in fields:
            if not hasattr(stats, field):
                return False, f"RuntimeStats misses {field}"
        try:
            stats.tasks_submitted = 9  # type: ignore[misc]
        except Exception:  # noqa: BLE001 - expected frozen error
            pass
        else:
            return False, "RuntimeStats must be immutable"
        if any(getattr(stats, field) != 0 for field in fields):
            return False, "fresh runtime stats must be all zero"
        return True, ""

    add("api:stats", stats_contract)

    def sleep_contract() -> tuple[bool, str]:
        for bad in (-1, float("nan"), float("inf"), True):
            try:
                module.sleep(bad)
            except ValueError:
                continue
            return False, f"sleep({bad!r}) must raise ValueError"

        def main(rt: Any):
            yield module.sleep(0.0005)
            return rt.now_us, rt.now

        rt = module.Runtime()
        now_us, now = rt.run(main, rt, name="main")
        if now_us != 500 or now != 0.0005:
            return False, f"virtual time after sleep(0.0005) is {now_us}/{now}"
        return True, ""

    add("api:sleep_and_clock", sleep_contract)

    def deadlock_contract() -> tuple[bool, str]:
        channel = module.Channel()

        def blocked():
            yield channel.recv()

        rt = module.Runtime()
        rt.submit(blocked, name="blocked")
        try:
            rt.run_until_idle()
        except module.DeadlockError as exc:
            if exc.pending != (1,) or str(exc) != "deadlock: 1 task(s) blocked: t1":
                return False, f"DeadlockError wrong: {exc.pending} {exc}"
            return True, ""
        return False, "blocked task did not raise DeadlockError"

    add("api:deadlock", deadlock_contract)

    return checks


# ---------------------------------------------------------------------------
# hidden cases
# ---------------------------------------------------------------------------


def _run_cases(solver: Any, baseline: Any, cases: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for name, func in cases:
        base_obs, base_err = _observe(baseline, func)
        if base_err is not None or base_obs is None:
            checks.append(
                {
                    "name": name,
                    "passed": False,
                    "detail": f"oracle failed: {base_err}",
                }
            )
            continue
        solver_obs, solver_err = _observe(solver, func)
        if solver_err is not None or solver_obs is None:
            checks.append({"name": name, "passed": False, "detail": solver_err})
            continue
        if solver_obs == base_obs:
            checks.append({"name": name, "passed": True, "detail": ""})
        else:
            checks.append(
                {"name": name, "passed": False, "detail": _first_diff(base_obs, solver_obs)}
            )
    return checks


def _public_tests(submission: Path) -> dict[str, Any]:
    rc, output = _run_pytest(submission, ["tests/test_public.py"], timeout=240)
    passed = rc == 0 and re.search(r"\b\d+ passed\b", output) is not None
    tail = "\n".join(output.strip().splitlines()[-4:])
    return {"name": "public_tests", "passed": passed, "returncode": rc, "tail": tail}


# ---------------------------------------------------------------------------
# performance
# ---------------------------------------------------------------------------


def _phase_run(mod: Any, phase: str, seed: int) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        observation = workloads.run_phase(mod, phase, seed)
        seconds = time.perf_counter() - started
        return {"ok": True, "seconds": seconds, "obs": observation, "error": None}
    except Exception as exc:  # noqa: BLE001 - solver failure is a result
        return {
            "ok": False,
            "seconds": time.perf_counter() - started,
            "obs": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _scaling_run(mod: Any, seed: int, tasks: int) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        observation = workloads.run_scaling(mod, seed, tasks)
        seconds = time.perf_counter() - started
        return {"ok": True, "seconds": seconds, "obs": observation, "error": None}
    except Exception as exc:  # noqa: BLE001 - solver failure is a result
        return {
            "ok": False,
            "seconds": time.perf_counter() - started,
            "obs": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _obs_matches(base: dict[str, Any] | None, solver: dict[str, Any] | None) -> bool:
    if base is None or solver is None:
        return False
    return all(base.get(key) == solver.get(key) for key in OBS_KEYS)


def _run_performance(solver: Any, baseline: Any) -> dict[str, Any]:
    seeds = hidden_spec.TIMING_SEEDS
    phases = hidden_spec.PHASES
    baseline_runs: list[dict[str, Any]] = []
    solver_runs: list[dict[str, Any]] = []
    for seed in seeds:
        base_entry: dict[str, Any] = {"seed": seed, "phases": {}}
        solver_entry: dict[str, Any] = {"seed": seed, "phases": {}}
        for phase in phases:
            base = _phase_run(baseline, phase, seed)
            sol = _phase_run(solver, phase, seed)
            base_entry["phases"][phase] = base
            solver_entry["phases"][phase] = sol
        baseline_runs.append(base_entry)
        solver_runs.append(solver_entry)

    def medians(side_runs: list[dict[str, Any]], side: str) -> dict[str, float]:
        result: dict[str, float] = {}
        for phase in phases:
            values = [
                run["phases"][phase]["seconds"]
                for run in side_runs
                if run["phases"][phase]["ok"]
            ]
            result[phase] = round(_median(values), 5)
        result["total"] = round(sum(result[phase] for phase in phases), 5)
        return result

    base_med = medians(baseline_runs, "baseline")
    sol_med = medians(solver_runs, "solver")

    def speedup(phase: str) -> float:
        if sol_med[phase] <= 0:
            return 0.0
        return round(base_med[phase] / sol_med[phase], 2)

    speedups = {phase: speedup(phase) for phase in phases}
    speedups["total"] = (
        round(base_med["total"] / sol_med["total"], 2) if sol_med["total"] > 0 else 0.0
    )

    baseline_sane = True
    solver_correct = True
    mismatch_details: list[str] = []
    for base_entry, solver_entry in zip(baseline_runs, solver_runs):
        for phase in phases:
            base = base_entry["phases"][phase]
            sol = solver_entry["phases"][phase]
            if not base["ok"] or not base["obs"] or not base["obs"].get("correct"):
                baseline_sane = False
                mismatch_details.append(f"seed {base_entry['seed']} {phase}: oracle failed")
                continue
            if not sol["ok"] or not sol["obs"] or not sol["obs"].get("correct"):
                solver_correct = False
                mismatch_details.append(
                    f"seed {base_entry['seed']} {phase}: solver error {sol['error']}"
                )
                continue
            if not _obs_matches(base["obs"], sol["obs"]):
                solver_correct = False
                mismatch_details.append(
                    f"seed {base_entry['seed']} {phase}: observation mismatch"
                )

    scaling: dict[str, Any] = {"small": hidden_spec.SCALING_SMALL, "large": hidden_spec.SCALING_LARGE}
    scaling_runs: dict[str, list[dict[str, Any]]] = {"baseline": [], "solver": []}
    for side, mod, side_seeds in (
        ("baseline", baseline, hidden_spec.SCALING_SEEDS_BASELINE),
        ("solver", solver, hidden_spec.SCALING_SEEDS_SOLVER),
    ):
        for seed in side_seeds:
            for tasks in (hidden_spec.SCALING_SMALL, hidden_spec.SCALING_LARGE):
                run = _scaling_run(mod, seed, tasks)
                run["seed"] = seed
                run["tasks"] = tasks
                scaling_runs[side].append(run)
    scaling_correct = True
    for base_run, sol_run in zip(
        scaling_runs["baseline"], scaling_runs["solver"]
    ):
        if not base_run["ok"] or not base_run["obs"] or not base_run["obs"].get("correct"):
            baseline_sane = False
        if not sol_run["ok"] or not sol_run["obs"] or not sol_run["obs"].get("correct"):
            scaling_correct = False
            mismatch_details.append(f"scaling seed {sol_run['seed']} tasks {sol_run['tasks']}: error")
        elif not _obs_matches(base_run["obs"], sol_run["obs"]):
            scaling_correct = False
            mismatch_details.append(
                f"scaling seed {sol_run['seed']} tasks {sol_run['tasks']}: observation mismatch"
            )

    def scaling_ratio(side: str) -> float:
        runs = scaling_runs[side]
        small = [run["seconds"] for run in runs if run["tasks"] == hidden_spec.SCALING_SMALL and run["ok"]]
        large = [run["seconds"] for run in runs if run["tasks"] == hidden_spec.SCALING_LARGE and run["ok"]]
        small_median = _median(small)
        large_median = _median(large)
        if small_median <= 0:
            return float("inf")
        return round(large_median / small_median, 3)

    baseline_scaling = scaling_ratio("baseline")
    solver_scaling = scaling_ratio("solver")
    scaling["baseline_ratio"] = baseline_scaling
    scaling["solver_ratio"] = solver_scaling
    scaling["baseline_runs_s"] = [round(run["seconds"], 4) for run in scaling_runs["baseline"]]
    scaling["solver_runs_s"] = [round(run["seconds"], 4) for run in scaling_runs["solver"]]
    scaling["solver_correct"] = scaling_correct

    gates = {
        "fanout": (
            speedups["fanout"] >= hidden_spec.MIN_SPEEDUP_FANOUT
            and sol_med["fanout"] <= hidden_spec.MAX_FANOUT_SECONDS
        ),
        "timers": (
            speedups["timers"] >= hidden_spec.MIN_SPEEDUP_TIMERS
            and sol_med["timers"] <= hidden_spec.MAX_TIMERS_SECONDS
        ),
        "channels": (
            speedups["channels"] >= hidden_spec.MIN_SPEEDUP_CHANNELS
            and sol_med["channels"] <= hidden_spec.MAX_CHANNELS_SECONDS
        ),
        "scopes": (
            speedups["scopes"] >= hidden_spec.MIN_SPEEDUP_SCOPES
            and sol_med["scopes"] <= hidden_spec.MAX_SCOPES_SECONDS
        ),
        "cancel": (
            speedups["cancel"] >= hidden_spec.MIN_SPEEDUP_CANCEL
            and sol_med["cancel"] <= hidden_spec.MAX_CANCEL_SECONDS
        ),
        "total": (
            speedups["total"] >= hidden_spec.MIN_SPEEDUP_TOTAL
            and sol_med["total"] <= hidden_spec.MAX_TOTAL_SECONDS
        ),
        "scaling": solver_scaling <= hidden_spec.MAX_SCALING_RATIO and scaling_correct,
    }
    gate_passed = (
        all(gates.values()) and solver_correct and scaling_correct and baseline_sane
    )

    score = 0.0
    if gate_passed:
        score = 13.0
        if speedups["total"] >= hidden_spec.BONUS_TOTAL_8:
            score += 3.0
        if speedups["total"] >= hidden_spec.BONUS_TOTAL_10:
            score += 2.0
        if speedups["fanout"] >= hidden_spec.BONUS_FANOUT_7:
            score += 2.0
        if speedups["timers"] >= hidden_spec.BONUS_TIMERS_10:
            score += 2.0
        if speedups["channels"] >= hidden_spec.BONUS_CHANNELS_6:
            score += 1.0
        if speedups["cancel"] >= hidden_spec.BONUS_CANCEL_7:
            score += 2.0

    def run_summary(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        summary = []
        for run in runs:
            phases_out = {}
            for phase in phases:
                entry = run["phases"][phase]
                phases_out[phase] = {
                    "ok": entry["ok"],
                    "seconds": round(entry["seconds"], 5),
                    "error": entry["error"],
                    "trace_digest": (entry["obs"] or {}).get("trace_digest"),
                }
            summary.append({"seed": run["seed"], "phases": phases_out})
        return summary

    return {
        "gate_passed": gate_passed,
        "gates": gates,
        "score": round(score, 2),
        "max": hidden_spec.PERFORMANCE_MAX,
        "seeds": list(seeds),
        "baseline_sane": baseline_sane,
        "solver_correct": solver_correct,
        "mismatch_details": mismatch_details[:8],
        "baseline_medians_s": base_med,
        "solver_medians_s": sol_med,
        "speedups": speedups,
        "scaling": scaling,
        "baseline_runs": run_summary(baseline_runs),
        "solver_runs": run_summary(solver_runs),
    }


# ---------------------------------------------------------------------------
# test quality
# ---------------------------------------------------------------------------


def _fault_names() -> list[Path]:
    faults_dir = VERIFIER_DIR / "faults"
    if not faults_dir.is_dir():
        return []
    return sorted(path for path in faults_dir.iterdir() if (path / "loom").is_dir())


def _test_quality(submission: Path, module: Any) -> dict[str, Any]:
    test_path = submission / "tests" / "test_optimized.py"
    result: dict[str, Any] = {
        "score": 0.0,
        "max": hidden_spec.TEST_QUALITY_MAX,
        "exists": test_path.is_file(),
        "test_functions": 0,
        "asserts": 0,
        "passes_on_solver": False,
        "faults_caught": [],
        "faults_total": 0,
        "blocking_passed": False,
        "notes": [],
    }
    if not test_path.is_file():
        result["notes"].append("tests/test_optimized.py is missing")
        return result
    try:
        text = test_path.read_text(encoding="utf-8")
        tree = ast.parse(text)
    except Exception as exc:  # noqa: BLE001
        result["notes"].append(f"cannot parse tests/test_optimized.py: {type(exc).__name__}: {exc}")
        return result
    test_functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]
    asserts = sum(1 for node in ast.walk(tree) if isinstance(node, ast.Assert))
    result["test_functions"] = len(test_functions)
    result["asserts"] = asserts
    result["test_names"] = [node.name for node in test_functions]

    rc, output = _run_pytest(submission, ["tests/test_optimized.py"], timeout=240)
    result["passes_on_solver"] = rc == 0 and re.search(r"\b\d+ passed\b", output) is not None
    if not result["passes_on_solver"]:
        result["notes"].append("tests/test_optimized.py does not pass on the submission")
        result["solver_output_tail"] = "\n".join(output.strip().splitlines()[-5:])
        return result

    score = 4.0
    structure_ok = len(test_functions) >= hidden_spec.MIN_TEST_FUNCTIONS and (
        asserts >= hidden_spec.MIN_TEST_ASSERTS
    )
    if structure_ok:
        score += 2.0
    result["structure_bonus"] = structure_ok

    faults = _fault_names()
    result["faults_total"] = len(faults)
    for fault in faults:
        temp_dir = Path(tempfile.mkdtemp(prefix="loom-fault-"))
        try:
            copy_dir = temp_dir / "submission"
            shutil.copytree(
                submission,
                copy_dir,
                ignore=shutil.ignore_patterns(
                    ".git",
                    "__pycache__",
                    ".pytest_cache",
                    ".ruff_cache",
                    ".mypy_cache",
                    "*.pyc",
                    ".venv",
                    "venv",
                ),
            )
            shutil.rmtree(copy_dir / "loom", ignore_errors=True)
            shutil.copytree(fault / "loom", copy_dir / "loom")
            fault_rc, fault_output = _run_pytest(copy_dir, ["tests/test_optimized.py"], timeout=180)
            caught = fault_rc != 0 and re.search(r"\b\d+ failed\b", fault_output) is not None
            result["faults_caught"].append({"fault": fault.name, "caught": caught})
        except Exception as exc:  # pragma: no cover
            result["faults_caught"].append(
                {"fault": fault.name, "caught": False, "error": str(exc)}
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    caught_count = sum(1 for item in result["faults_caught"] if item["caught"])
    if caught_count >= hidden_spec.FAULTS_REQUIRED:
        score += 4.0
        result["blocking_passed"] = True
    elif caught_count == 1:
        score += 2.0
    result["score"] = round(score, 2)
    return result


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def _read_sources(submission: Path) -> dict[str, str]:
    sources: dict[str, str] = {}
    loom_dir = submission / "loom"
    if not loom_dir.is_dir():
        return sources
    for path in sorted(loom_dir.rglob("*.py")):
        rel = path.relative_to(submission).as_posix()
        try:
            sources[rel] = path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001 - unreadable files are reported elsewhere
            continue
    return sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LOOM hidden verifier")
    parser.add_argument("--submission", default="/app")
    parser.add_argument("--out", default=None, help="write full result JSON here")
    parser.add_argument("--reward-dir", default=None, help="write reward.txt and rubric.json here")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    submission = Path(args.submission).resolve()
    started = time.time()
    manifest = json.loads((VERIFIER_DIR / "manifest.json").read_text(encoding="utf-8"))
    scope = scope_check.check_scope(submission, manifest)

    module, import_error = _load_submission(submission)
    result: dict[str, Any] = {
        "task": hidden_spec.TASK_NAME,
        "submission": str(submission),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "verifier_version": hidden_spec.VERIFIER_VERSION,
    }

    if module is None:
        result.update(
            {
                "reward": 0.0,
                "resolved": False,
                "rubric_score": 0.0,
                "blocking": {
                    "correctness": False,
                    "performance": False,
                    "concurrency": False,
                    "scope": bool(scope["ok"]),
                    "test_quality": False,
                },
                "import_error": import_error,
                "scope": scope,
            }
        )
        _emit(result, args)
        if not args.quiet:
            print(f"import failed: {import_error}")
        return 0

    baseline, baseline_error = None, None
    if (VERIFIER_DIR / "baseline_loom" / "__init__.py").is_file():
        try:
            baseline = _load_package("baseline_loom", VERIFIER_DIR / "baseline_loom")
        except Exception as exc:  # pragma: no cover
            baseline_error = f"{type(exc).__name__}: {exc}"
    else:
        baseline_error = "baseline_loom package is missing"

    api_checks = _api_checks(module)
    core_checks = _run_cases(module, baseline, hidden_cases.CORE_CASES) if baseline else []
    concurrency_checks = (
        _run_cases(module, baseline, hidden_cases.CONCURRENCY_CASES) if baseline else []
    )
    public = _public_tests(submission)
    sources = _read_sources(submission)
    quality = quality_check.run_quality_checks(sources, module)
    style = style_check.run_style_checks(sources)
    test_quality = _test_quality(submission, module)

    if baseline is None:
        performance = {
            "gate_passed": False,
            "gates": {},
            "score": 0.0,
            "max": hidden_spec.PERFORMANCE_MAX,
            "baseline_sane": False,
            "solver_correct": False,
            "mismatch_details": [f"baseline unavailable: {baseline_error}"],
            "speedups": {},
            "solver_medians_s": {},
            "baseline_medians_s": {},
            "scaling": {},
        }
    else:
        performance = _run_performance(module, baseline)

    api_ok = all(item["passed"] for item in api_checks)
    core_ok = all(item["passed"] for item in core_checks)
    concurrency_ok = all(item["passed"] for item in concurrency_checks)
    public_ok = bool(public["passed"])
    perf_correct = bool(performance.get("solver_correct"))
    correctness_ok = api_ok and core_ok and public_ok and perf_correct
    perf_ok = bool(performance.get("gate_passed"))
    scope_ok = bool(scope["ok"])
    test_ok = bool(test_quality.get("blocking_passed"))

    blocking = {
        "correctness": correctness_ok,
        "performance": perf_ok,
        "concurrency": concurrency_ok,
        "scope": scope_ok,
        "test_quality": test_ok,
    }

    correctness_score = hidden_spec.CORRECTNESS_SCORE if correctness_ok else 0.0
    performance_score = float(performance.get("score", 0.0))
    concurrency_score = hidden_spec.CONCURRENCY_SCORE if concurrency_ok else 0.0
    quality_score = float(quality.get("score", 0.0))
    test_quality_score = float(test_quality.get("score", 0.0))
    scope_score = hidden_spec.SCOPE_SCORE if scope_ok else 0.0
    conventions_score = float(style.get("score", 0.0))

    total = round(
        correctness_score
        + performance_score
        + concurrency_score
        + quality_score
        + test_quality_score
        + scope_score
        + conventions_score,
        2,
    )
    resolved = all(blocking.values()) and total >= hidden_spec.RESOLVE_SCORE
    reward = 1.0 if resolved else 0.0

    failed = [
        {"name": item["name"], "detail": item["detail"]}
        for item in [*api_checks, *core_checks, *concurrency_checks]
        if not item["passed"]
    ]
    if not public_ok:
        failed.append({"name": "public_tests", "detail": public.get("tail", "")})

    result.update(
        {
            "reward": reward,
            "resolved": resolved,
            "rubric_score": total,
            "blocking": blocking,
            "dimensions": {
                "correctness": {
                    "score": correctness_score,
                    "max": hidden_spec.CORRECTNESS_SCORE,
                    "passed": correctness_ok,
                    "api_ok": api_ok,
                    "core_cases_ok": core_ok,
                    "public_ok": public_ok,
                    "timing_outputs_ok": perf_correct,
                },
                "performance": {
                    "score": performance_score,
                    "max": hidden_spec.PERFORMANCE_MAX,
                    "passed": perf_ok,
                    "speedups": performance.get("speedups"),
                    "solver_medians_s": performance.get("solver_medians_s"),
                    "baseline_medians_s": performance.get("baseline_medians_s"),
                    "scaling": performance.get("scaling"),
                    "gates": performance.get("gates"),
                },
                "concurrency": {
                    "score": concurrency_score,
                    "max": hidden_spec.CONCURRENCY_SCORE,
                    "passed": concurrency_ok,
                },
                "code_quality": {"score": quality_score, "max": hidden_spec.QUALITY_MAX},
                "test_quality": {
                    "score": test_quality_score,
                    "max": hidden_spec.TEST_QUALITY_MAX,
                    "passed": test_ok,
                    "faults_caught": sum(
                        1 for item in test_quality.get("faults_caught", []) if item.get("caught")
                    ),
                    "faults_total": test_quality.get("faults_total"),
                },
                "scope": {"score": scope_score, "max": hidden_spec.SCOPE_SCORE, "passed": scope_ok},
                "conventions": {"score": conventions_score, "max": hidden_spec.CONVENTIONS_MAX},
            },
            "details": {
                "api": api_checks,
                "core_cases": core_checks,
                "concurrency_cases": concurrency_checks,
                "failed": failed,
                "public": public,
                "performance": performance,
                "code_quality": quality,
                "conventions": style,
                "test_quality": test_quality,
                "scope": scope,
            },
            "elapsed_s": round(time.time() - started, 2),
        }
    )
    _emit(result, args)

    if not args.quiet:
        print(
            f"rubric={total:.2f}/100 resolved={resolved} reward={reward:.0f} | "
            f"correctness={correctness_ok} performance={perf_ok} "
            f"concurrency={concurrency_ok} scope={scope_ok} test_quality={test_ok}"
        )
        if failed:
            first = failed[0]
            print(f"failed checks: {len(failed)} (first: {first['name']} — {first['detail'][:160]})")
        if performance.get("mismatch_details"):
            print("performance mismatches:", performance["mismatch_details"][:3])
        elif performance.get("speedups"):
            print(
                f"speedups={performance['speedups']} "
                f"solver_total={performance.get('solver_medians_s', {}).get('total')}s "
                f"baseline_total={performance.get('baseline_medians_s', {}).get('total')}s"
            )
            print(
                f"scaling={performance.get('scaling', {}).get('solver_ratio')}x "
                f"(baseline {performance.get('scaling', {}).get('baseline_ratio')}x)"
            )
        caught = sum(1 for item in test_quality.get("faults_caught", []) if item.get("caught"))
        print(
            f"quality={quality_score}/10 conventions={conventions_score}/5 "
            f"test_quality={test_quality_score}/10 "
            f"faults_caught={caught}/{test_quality.get('faults_total')}"
        )
    return 0


def _emit(result: dict[str, Any], args: argparse.Namespace) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    if args.reward_dir:
        reward_dir = Path(args.reward_dir)
        reward_dir.mkdir(parents=True, exist_ok=True)
        (reward_dir / "reward.txt").write_text(f"{result['reward']:.0f}\n", encoding="utf-8")
        (reward_dir / "rubric.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
