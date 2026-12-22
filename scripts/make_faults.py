#!/usr/bin/env python
"""Regenerate the three injected semantic faults from the reference solution.

Each fault is a single-point edit of ``harbor/solution/loom/runtime.py``; the
resulting package is written to ``harbor/tests/verifier/faults/<name>/loom``.
The hidden verifier swaps the candidate ``loom/`` for each fault and re-runs
``tests/test_optimized.py`` to measure whether the candidate's tests catch it.

Usage (from the repository root)::

    python scripts/make_faults.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOLUTION = ROOT / "harbor" / "solution" / "loom"
FAULTS = ROOT / "harbor" / "tests" / "verifier" / "faults"

# name -> (old, new, description)
PATCHES: dict[str, tuple[str, str, str]] = {
    "fault_owner_exit": (
        '        self._record("task.finish", f"t{task.id} {suffix}")\n'
        "        for scope in task._owned_scopes:\n"
        "            if not scope._completed:\n"
        "                self._cancel_scope(scope)\n"
        "        self._wake_task_joiners(task)\n",
        '        self._record("task.finish", f"t{task.id} {suffix}")\n'
        "        self._wake_task_joiners(task)\n",
        "a task that exits normally does not cancel the scopes it owns",
    ),
    "fault_join_order": (
        "    def _wake_task_joiners(self, task: TaskHandle) -> None:\n"
        "        entries = [entry for entry in task._joiners if entry.active]\n"
        "        task._joiners.clear()\n"
        "        for entry in sorted(entries, key=lambda item: item.task.id):\n",
        "    def _wake_task_joiners(self, task: TaskHandle) -> None:\n"
        "        entries = [entry for entry in task._joiners if entry.active]\n"
        "        task._joiners.clear()\n"
        "        for entry in entries:\n",
        "joiners of a finished task are woken in blocking order instead of task-id order",
    ),
    "fault_cancel_self": (
        "                if task._cancel_requested:\n"
        "                    send_exc = Cancelled(task.id, task.name)\n"
        "                    send_value = None\n"
        "                    continue\n",
        "",
        "the cancellation flag is not checked when a task yields its next request",
    ),
}


def main() -> int:
    if not (SOLUTION / "runtime.py").is_file():
        print("reference solution not found")
        return 1
    FAULTS.mkdir(parents=True, exist_ok=True)
    for name, (old, new, description) in PATCHES.items():
        target = FAULTS / name / "loom"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(
            SOLUTION,
            target,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        runtime = target / "runtime.py"
        text = runtime.read_text(encoding="utf-8")
        count = text.count(old)
        if count != 1:
            print(f"{name}: expected exactly one match, found {count}")
            return 1
        runtime.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        print(f"{name}: {description}")
    print("FAULTS: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
