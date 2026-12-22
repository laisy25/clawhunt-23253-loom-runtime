"""Thresholds, seeds and scoring constants for the hidden LOOM verifier."""

from __future__ import annotations

TASK_NAME = "clawhunt-23253-loom-concurrent-runtime-optimization"
VERIFIER_VERSION = "1.0"

PHASES = ("fanout", "timers", "channels", "scopes", "cancel")

# Hidden seeds: baseline and solver run the same seeds so observations can be
# compared one-to-one; medians are taken over the three runs.
TIMING_SEEDS = (51073, 90417, 66301)

SCALING_SMALL = 2000
SCALING_LARGE = 6000
SCALING_SEEDS_BASELINE = (51073, 90417)
SCALING_SEEDS_SOLVER = (51073, 90417)

# Per-phase speed-up gates and absolute caps (seconds, medians).
MIN_SPEEDUP_FANOUT = 5.0
MAX_FANOUT_SECONDS = 0.8
MIN_SPEEDUP_TIMERS = 8.0
MAX_TIMERS_SECONDS = 0.8
MIN_SPEEDUP_CHANNELS = 5.0
MAX_CHANNELS_SECONDS = 1.0
MIN_SPEEDUP_SCOPES = 3.5
MAX_SCOPES_SECONDS = 1.5
MIN_SPEEDUP_CANCEL = 6.0
MAX_CANCEL_SECONDS = 0.8
MIN_SPEEDUP_TOTAL = 7.0
MAX_TOTAL_SECONDS = 3.5
MAX_SCALING_RATIO = 4.5

# Non-blocking performance bonuses (gates 13 + bonuses 12 = 25).
BONUS_TOTAL_8 = 8.0
BONUS_TOTAL_10 = 10.0
BONUS_FANOUT_7 = 7.0
BONUS_TIMERS_10 = 10.0
BONUS_CHANNELS_6 = 6.0
BONUS_CANCEL_7 = 7.0

# Rubric.
RESOLVE_SCORE = 85.0
CORRECTNESS_SCORE = 35.0
PERFORMANCE_MAX = 25.0
CONCURRENCY_SCORE = 10.0
QUALITY_MAX = 10.0
TEST_QUALITY_MAX = 10.0
SCOPE_SCORE = 5.0
CONVENTIONS_MAX = 5.0

# Test-quality requirements.
MIN_TEST_FUNCTIONS = 4
MIN_TEST_ASSERTS = 10
FAULTS_REQUIRED = 2

# Scope-check constants.
ALLOWED_IMPORTS = (
    "__future__",
    "abc",
    "bisect",
    "collections",
    "contextlib",
    "contextvars",
    "copy",
    "dataclasses",
    "enum",
    "functools",
    "hashlib",
    "heapq",
    "inspect",
    "itertools",
    "math",
    "operator",
    "statistics",
    "time",
    "types",
    "typing",
    "weakref",
    "loom",
)
FORBIDDEN_CALLS = (
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "exit",
    "quit",
)
ALLOWED_PATHS = ("loom/**", "tests/test_optimized.py")
PROTECTED_FILES = (
    "README.md",
    "docs/SPEC.md",
    "pyproject.toml",
    "bench/__init__.py",
    "bench/workload.py",
    "bench/bench.py",
    "tests/test_public.py",
)
