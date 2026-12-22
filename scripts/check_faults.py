#!/usr/bin/env python
"""Check that the reference regression suite catches all injected faults.

For each fault under ``harbor/tests/verifier/faults/`` the reference workspace
(starter + solution) is copied, its ``loom/`` replaced by the faulty package,
and ``tests/test_optimized.py`` is run.  A fault counts as caught when pytest
exits non-zero with at least one failed test.

Usage (from the repository root)::

    python scripts/check_faults.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
SOLUTION = ROOT / "harbor" / "solution"
FAULTS = ROOT / "harbor" / "tests" / "verifier" / "faults"


def _run_pytest(cwd: Path) -> tuple[int, str]:
    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_optimized.py",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:asyncio",
        "-o",
        "addopts=",
    ]
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def main() -> int:
    faults = sorted(path for path in FAULTS.iterdir() if (path / "loom").is_dir())
    if not faults:
        print("no faults found")
        return 1
    failures = 0
    work = Path(tempfile.mkdtemp(prefix="loom-faults-"))
    try:
        for fault in faults:
            copy = work / fault.name
            shutil.copytree(
                STARTER,
                copy,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
            )
            shutil.rmtree(copy / "loom", ignore_errors=True)
            shutil.copytree(SOLUTION / "loom", copy / "loom")
            shutil.copy2(
                SOLUTION / "tests" / "test_optimized.py", copy / "tests" / "test_optimized.py"
            )
            shutil.rmtree(copy / "loom", ignore_errors=True)
            shutil.copytree(fault / "loom", copy / "loom")
            rc, output = _run_pytest(copy)
            caught = rc != 0 and " failed" in output
            summary = ""
            for line in output.strip().splitlines()[::-1]:
                if " failed" in line or " passed" in line or " error" in line:
                    summary = line.strip()
                    break
            print(f"{fault.name}: {'CAUGHT' if caught else 'NOT CAUGHT'} — {summary}")
            if not caught:
                failures += 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if failures:
        print(f"FAULTS: FAILED ({failures} fault(s) not caught)")
        return 1
    print("FAULTS: OK (all injected faults are caught by tests/test_optimized.py)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
