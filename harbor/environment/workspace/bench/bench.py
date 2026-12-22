"""Public benchmark for the LOOM runtime (protected; do not modify).

Usage (from the workspace root)::

    python bench/bench.py                      # default seed 23253, public scale
    python bench/bench.py --seed 23253 --scale 1.0
    python bench/bench.py --json               # machine-readable output

Each phase runs in a fresh ``Runtime``; timings are wall-clock seconds for the
whole phase (runtime construction, task submission and the run).  The hidden
acceptance suite measures the same phases at larger hidden sizes and compares
the outputs against the unmodified starter.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bench import workload  # noqa: E402
import loom  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LOOM public benchmark")
    parser.add_argument("--seed", type=int, default=23253)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--phase", default=None, help="run only one phase")
    args = parser.parse_args(argv)

    phases = [args.phase] if args.phase else list(workload.PHASES)
    observations: dict[str, dict] = {}
    timings: dict[str, float] = {}
    for phase in phases:
        started = time.perf_counter()
        observation = workload.run_phase(loom, phase, args.seed, args.scale)
        timings[phase] = round(time.perf_counter() - started, 4)
        observations[phase] = observation
    total = round(sum(timings.values()), 4)

    if args.json:
        print(
            json.dumps(
                {
                    "seed": args.seed,
                    "scale": args.scale,
                    "timings": timings,
                    "total": total,
                    "observations": observations,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return 0

    print(f"LOOM public benchmark · seed={args.seed} scale={args.scale}")
    print(f"{'phase':10s} {'seconds':>9s} {'correct':>8s} {'tasks':>7s} {'events':>8s}  trace")
    for phase in phases:
        observation = observations[phase]
        tasks = observation.get("tasks", observation.get("producers", 0) * 2 + 2)
        print(
            f"{phase:10s} {timings[phase]:9.4f} {str(observation['correct']):>8s} "
            f"{tasks:7d} {observation['trace_len']:8d}  {observation['trace_digest'][:12]}"
        )
        if not observation["correct"]:
            print(f"  expected={observation['expected']!r} result={observation['result']!r}")
    print(f"{'total':10s} {total:9.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
