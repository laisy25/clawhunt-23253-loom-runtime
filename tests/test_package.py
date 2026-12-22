"""Package-level acceptance tests for the LOOM task deliverable (repo root).

These tests check the *deliverable* (four parts, executable rubric, strong
model trial, sources & licenses, evidence, checksums) rather than the runtime
itself.  Runtime tests live in ``harbor/environment/workspace/tests/`` (public),
``harbor/solution/tests/test_optimized.py`` (reference regression) and the
hidden verifier under ``harbor/tests/verifier/``.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARBOR = ROOT / "harbor"
STARTER = HARBOR / "environment" / "workspace"
SOLUTION = HARBOR / "solution"
VERIFIER = HARBOR / "tests" / "verifier"
EVIDENCE = ROOT / "evidence"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_four_parts_present() -> None:
    """Acceptance 1: task, environment, reference solution, rubric and blocking criteria."""
    required = [
        # task / instruction
        ROOT / "TASK.md",
        HARBOR / "instruction.md",
        HARBOR / "task.toml",
        # environment + starter workspace
        HARBOR / "environment" / "Dockerfile",
        STARTER / "loom" / "__init__.py",
        STARTER / "loom" / "runtime.py",
        STARTER / "loom" / "channels.py",
        STARTER / "loom" / "scope.py",
        STARTER / "loom" / "tasks.py",
        STARTER / "loom" / "requests.py",
        STARTER / "loom" / "errors.py",
        STARTER / "loom" / "config.py",
        STARTER / "loom" / "context.py",
        STARTER / "loom" / "trace.py",
        STARTER / "bench" / "workload.py",
        STARTER / "bench" / "bench.py",
        STARTER / "bench" / "__init__.py",
        STARTER / "tests" / "test_public.py",
        STARTER / "docs" / "SPEC.md",
        STARTER / "README.md",
        STARTER / "pyproject.toml",
        # reference solution
        SOLUTION / "solve.sh",
        SOLUTION / "loom" / "__init__.py",
        SOLUTION / "loom" / "runtime.py",
        SOLUTION / "loom" / "channels.py",
        SOLUTION / "loom" / "scope.py",
        SOLUTION / "loom" / "tasks.py",
        SOLUTION / "loom" / "requests.py",
        SOLUTION / "loom" / "errors.py",
        SOLUTION / "loom" / "config.py",
        SOLUTION / "loom" / "context.py",
        SOLUTION / "loom" / "trace.py",
        SOLUTION / "tests" / "test_optimized.py",
        # verifier / hidden tests
        HARBOR / "tests" / "test.sh",
        VERIFIER / "run_verifier.py",
        VERIFIER / "hidden_cases.py",
        VERIFIER / "hidden_spec.py",
        VERIFIER / "workloads.py",
        VERIFIER / "manifest.json",
        VERIFIER / "quality_check.py",
        VERIFIER / "style_check.py",
        VERIFIER / "scope_check.py",
        VERIFIER / "baseline_loom" / "runtime.py",
        # rubric / blocking / governance
        ROOT / "RUBRIC.md",
        ROOT / "BLOCKING_CRITERIA.md",
        ROOT / "SOURCES_AND_LICENSES.md",
        ROOT / "MODEL_TRIAL.md",
        ROOT / "README.md",
        ROOT / "LICENSE",
        ROOT / "LICENSE-DOCS.md",
        ROOT / "identify.py",
        ROOT / "scripts" / "run_local_check.py",
        ROOT / "scripts" / "crosscheck.py",
        ROOT / "scripts" / "check_faults.py",
        ROOT / "scripts" / "make_manifest.py",
        ROOT / "scripts" / "make_faults.py",
        ROOT / "scripts" / "make_sha256sums.py",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    assert not missing, f"missing deliverable files: {missing}"
    faults = sorted(
        path.name for path in (VERIFIER / "faults").iterdir() if (path / "loom").is_dir()
    )
    assert faults == [
        "fault_cancel_self",
        "fault_join_order",
        "fault_owner_exit",
    ]
    assert _read(ROOT / "TASK.md") == _read(HARBOR / "instruction.md")


def test_harbor_task_definition() -> None:
    """Harbor schema 1.4 layout: instruction, task.toml, environment, solution, tests."""
    config = tomllib.loads(_read(HARBOR / "task.toml"))
    assert config["schema_version"] == "1.4"
    assert "/" in config["task"]["name"]
    assert config["environment"]["workdir"] == "/app"
    assert config["environment"]["network_mode"] == "no-network"
    assert config["verifier"]["timeout_sec"] >= 600
    assert config["agent"]["timeout_sec"] >= 1800

    dockerfile = _read(HARBOR / "environment" / "Dockerfile")
    assert "COPY workspace/ /app/" in dockerfile
    assert "pytest==" in dockerfile and "ruff==" in dockerfile

    test_sh = _read(HARBOR / "tests" / "test.sh")
    assert "run_verifier.py" in test_sh and "/logs/verifier" in test_sh and "reward.txt" in test_sh

    solve_sh = _read(SOLUTION / "solve.sh")
    assert "test_optimized.py" in solve_sh and "/app" in solve_sh

    instruction = _read(HARBOR / "instruction.md")
    for keyword in ("5.0×", "8.0×", "3.5×", "4.5", "test_optimized.py", "SPEC.md", "修改范围"):
        assert keyword in instruction, f"instruction.md is missing {keyword!r}"


def test_manifest_matches_starter() -> None:
    """BC-4: protected files are exactly what the manifest records."""
    manifest = _load_json(VERIFIER / "manifest.json")
    protected = manifest["protected"]
    assert len(protected) == 7
    for rel, digest in protected.items():
        assert _sha256(STARTER / rel) == digest, f"starter {rel} does not match manifest"
    assert not any(rel.startswith("loom/") for rel in protected)
    assert "tests/test_optimized.py" not in protected
    assert manifest["allowed"] == ["loom/**", "tests/test_optimized.py"]
    assert "contextvars" in manifest["allowed_imports"]
    assert not (STARTER / "tests" / "test_optimized.py").exists()


def test_rubric_executable_and_covers_dimensions() -> None:
    """Acceptance 2: rubric covers code quality, test quality, scope and conventions."""
    rubric = _read(ROOT / "RUBRIC.md")
    for required in (
        "正确性",
        "性能",
        "并发语义一致性",
        "代码质量",
        "测试质量",
        "修改范围",
        "代码规范",
    ):
        assert required in rubric, f"RUBRIC.md misses dimension {required}"
    for code_file in (
        "quality_check.py",
        "style_check.py",
        "scope_check.py",
        "run_verifier.py",
    ):
        assert (VERIFIER / code_file).is_file()
    spec = _read(VERIFIER / "hidden_spec.py")
    for constant in (
        "MIN_SPEEDUP_FANOUT = 5.0",
        "MAX_FANOUT_SECONDS = 0.8",
        "MIN_SPEEDUP_TIMERS = 8.0",
        "MAX_TIMERS_SECONDS = 0.8",
        "MIN_SPEEDUP_CHANNELS = 5.0",
        "MAX_CHANNELS_SECONDS = 1.0",
        "MIN_SPEEDUP_SCOPES = 3.5",
        "MAX_SCOPES_SECONDS = 1.5",
        "MIN_SPEEDUP_CANCEL = 6.0",
        "MAX_CANCEL_SECONDS = 0.8",
        "MIN_SPEEDUP_TOTAL = 7.0",
        "MAX_TOTAL_SECONDS = 3.5",
        "MAX_SCALING_RATIO = 4.5",
        "RESOLVE_SCORE = 85.0",
    ):
        assert constant in spec, f"hidden_spec.py misses {constant!r}"
    blocking = _read(ROOT / "BLOCKING_CRITERIA.md")
    for gate in ("BC-1", "BC-2", "BC-3", "BC-4", "BC-5"):
        assert gate in blocking, f"BLOCKING_CRITERIA.md misses {gate}"
    verifier = _read(VERIFIER / "run_verifier.py")
    for marker in (
        "correctness_score = hidden_spec.CORRECTNESS_SCORE",
        "concurrency_score = hidden_spec.CONCURRENCY_SCORE",
        "quality_score = float(quality.get",
        "test_quality_score = float(test_quality.get",
        "scope_score = hidden_spec.SCOPE_SCORE",
        "conventions_score = float(style.get",
        "reward = 1.0 if resolved else 0.0",
    ):
        assert marker in verifier, f"run_verifier.py misses scoring marker {marker!r}"


def test_reference_and_baseline_packages() -> None:
    """Baseline copy equals the starter; faults differ from the reference in one place."""
    starter_files = sorted(path.name for path in (STARTER / "loom").glob("*.py"))
    for name in starter_files:
        assert _sha256(VERIFIER / "baseline_loom" / name) == _sha256(
            STARTER / "loom" / name
        ), f"baseline_loom/{name} drifted from the starter"
    for fault in ("fault_cancel_self", "fault_join_order", "fault_owner_exit"):
        fault_dir = VERIFIER / "faults" / fault / "loom"
        changed = [
            path.name
            for path in sorted(fault_dir.glob("*.py"))
            if _sha256(path) != _sha256(SOLUTION / "loom" / path.name)
        ]
        assert changed == ["runtime.py"], f"{fault} should change only runtime.py, got {changed}"
    reference_runtime = _read(SOLUTION / "loom" / "runtime.py")
    assert "heapq.heappush" in reference_runtime and "deque()" in reference_runtime
    assert "scope._remaining -= 1" in reference_runtime
    starter_runtime = _read(STARTER / "loom" / "runtime.py")
    assert "self._ready.pop(0)" in starter_runtime
    assert "min(self._timers" in starter_runtime
    assert "sum(1 for item in scope._children" in starter_runtime


def test_evidence_reports() -> None:
    """Acceptance 1/2/3 evidence: tests green, reference 100, baseline 65, calibration 0."""
    tests = _read(EVIDENCE / "tests.txt")
    first_summary = next((line for line in tests.splitlines() if " passed" in line), "")
    assert first_summary and "failed" not in first_summary, first_summary
    crosscheck = _read(EVIDENCE / "golden_crosscheck.txt")
    assert "CROSSCHECK: OK" in crosscheck
    mutants = _read(EVIDENCE / "mutants.txt")
    assert "FAULTS: OK" in mutants and "CAUGHT" in mutants
    identify = _read(EVIDENCE / "identify_check.txt")
    assert "no substantive overlap" in identify

    reference = _load_json(EVIDENCE / "verifier_reference.json")
    assert reference["rubric_score"] == 100.0, reference["rubric_score"]
    assert reference["resolved"] is True and reference["reward"] == 1.0
    assert all(reference["blocking"].values())
    assert (EVIDENCE / "reward_reference" / "reward.txt").read_text(encoding="utf-8").strip() == "1"
    perf = reference["details"]["performance"]
    assert perf["gates"]["fanout"] and perf["gates"]["timers"] and perf["gates"]["channels"]
    assert perf["gates"]["scopes"] and perf["gates"]["cancel"] and perf["gates"]["total"]
    assert perf["gates"]["scaling"]
    assert perf["speedups"]["total"] >= 7.0
    assert perf["scaling"]["solver_ratio"] <= 4.5
    assert (
        sum(1 for item in reference["details"]["test_quality"]["faults_caught"] if item["caught"])
        == 3
    )

    baseline = _load_json(EVIDENCE / "verifier_baseline.json")
    assert baseline["rubric_score"] == 65.0, baseline["rubric_score"]
    assert baseline["resolved"] is False and baseline["reward"] == 0.0
    assert baseline["blocking"]["correctness"] is True
    assert baseline["blocking"]["concurrency"] is True
    assert baseline["blocking"]["performance"] is False
    assert baseline["blocking"]["test_quality"] is False
    assert (EVIDENCE / "reward_baseline" / "reward.txt").read_text(encoding="utf-8").strip() == "0"

    calibration = _read(EVIDENCE / "calibration.md")
    for label in ("weak_tests", "scope_violation", "semantic_fault", "no_tests"):
        assert label in calibration, f"calibration.md misses {label}"
        result = _load_json(EVIDENCE / f"verifier_{label}.json")
        assert result["reward"] == 0.0, f"{label} must not resolve"
        assert result["resolved"] is False, f"{label} must not resolve"
    weak = _load_json(EVIDENCE / "verifier_weak_tests.json")
    assert weak["blocking"]["test_quality"] is False
    scope = _load_json(EVIDENCE / "verifier_scope_violation.json")
    assert scope["blocking"]["scope"] is False
    fault = _load_json(EVIDENCE / "verifier_semantic_fault.json")
    assert fault["blocking"]["concurrency"] is False
    assert fault["blocking"]["test_quality"] is False
    assert fault["blocking"]["correctness"] is True  # public/core/timing still pass
    no_tests = _load_json(EVIDENCE / "verifier_no_tests.json")
    assert no_tests["blocking"]["test_quality"] is False


def test_model_trial_artifacts() -> None:
    """Acceptance 3: at least one mainstream strong-model trial with output and score."""
    trial = EVIDENCE / "model_trial"
    for name in (
        "prompt.md",
        "provenance.txt",
        "report.md",
        "verifier_result.json",
        "verifier_summary.txt",
        "submission/trial.diff",
    ):
        assert (trial / name).is_file(), f"missing model trial artifact {name}"
    prompt = _read(trial / "prompt.md")
    assert "loom" in prompt.lower() and "TASK.md" in prompt
    model_doc = _read(ROOT / "MODEL_TRIAL.md")
    assert "DeepSeek" in model_doc or "deepseek" in model_doc
    assert "试做" in model_doc
    result = _load_json(trial / "verifier_result.json")
    assert "rubric_score" in result and "blocking" in result
    report = _read(trial / "report.md")
    assert len(report) > 200, "trial report is too short"


def test_sources_license_and_originality() -> None:
    """Acceptance 4: sources and licensing, synthetic data only, no credentials."""
    sources = _read(ROOT / "SOURCES_AND_LICENSES.md")
    for keyword in ("原创", "合成", "MIT", "CC BY 4.0", "CC0", "无真实", "训练"):
        assert keyword in sources, f"SOURCES_AND_LICENSES.md misses {keyword!r}"
    assert "MIT License" in _read(ROOT / "LICENSE")
    assert "CC BY 4.0" in _read(ROOT / "LICENSE-DOCS.md")
    assert "CC0" in _read(ROOT / "LICENSE-DOCS.md")
    for forbidden in ("password", "api_key", "secret", "token=", "BEGIN PRIVATE KEY"):
        assert forbidden not in _read(ROOT / "TASK.md").lower()
    assert "no substantive overlap" in _read(EVIDENCE / "identify_check.txt")


def test_starter_workspace_is_clean() -> None:
    """The starter workspace contains no solution or hidden material."""
    starter_tests = sorted(path.name for path in (STARTER / "tests").iterdir() if path.is_file())
    assert starter_tests == ["test_public.py"]
    assert not (STARTER / "loom" / "__pycache__").exists()
    assert not any("fault" in path.name for path in STARTER.rglob("*"))
    assert _sha256(STARTER / "loom" / "runtime.py") != _sha256(
        SOLUTION / "loom" / "runtime.py"
    )
    public = _read(STARTER / "tests" / "test_public.py")
    assert "SECRET" not in public and "hidden_spec" not in public
    assert "baseline_loom" not in public


def test_docker_not_falsified() -> None:
    """Docker/Harbor container execution is honestly declared as not run locally."""
    readme = _read(ROOT / "README.md")
    assert "Docker" in readme
    assert "未实跑" in readme or "未执行" in readme
    assert not (EVIDENCE / "container").exists(), "no container evidence may be claimed"
    sources = _read(ROOT / "SOURCES_AND_LICENSES.md")
    assert "Docker" in sources


def test_checksums_match() -> None:
    """SHA256SUMS and evidence/MANIFEST.sha256 cover the delivered files."""
    sums = ROOT / "SHA256SUMS"
    assert sums.is_file(), "SHA256SUMS is missing"
    entries = [line for line in _read(sums).splitlines() if line.strip()]
    assert len(entries) >= 55, f"only {len(entries)} checksum entries"
    listed: set[str] = set()
    for line in entries:
        digest, rel = line.split("  ", 1)
        listed.add(rel)
        target = ROOT / rel
        assert target.is_file(), f"SHA256SUMS lists missing file {rel}"
        assert _sha256(target) == digest, f"SHA256SUMS digest mismatch for {rel}"
    for required in (
        "TASK.md",
        "harbor/instruction.md",
        "RUBRIC.md",
        "MODEL_TRIAL.md",
        "harbor/tests/verifier/run_verifier.py",
        "harbor/solution/loom/runtime.py",
        "evidence/verifier_reference.json",
    ):
        assert required in listed, f"SHA256SUMS misses {required}"
    manifest_path = EVIDENCE / "MANIFEST.sha256"
    assert manifest_path.is_file(), "evidence/MANIFEST.sha256 is missing"
    for line in _read(manifest_path).splitlines():
        if not line.strip():
            continue
        digest, rel = line.split("  ", 1)
        target = EVIDENCE / rel
        assert target.is_file(), f"evidence manifest lists missing file {rel}"
        assert _sha256(target) == digest, f"evidence manifest digest mismatch for {rel}"
