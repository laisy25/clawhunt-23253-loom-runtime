#!/usr/bin/env python
"""Regenerate ``harbor/tests/verifier/manifest.json`` and the baseline oracle copy.

The manifest records the SHA-256 of every protected starter file, the allowed
modification paths, the import whitelist and the forbidden-call list.  The
unmodified starter ``loom/`` package is copied to
``harbor/tests/verifier/baseline_loom/`` as the behavioural oracle.

Usage (from the repository root)::

    python scripts/make_manifest.py
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
VERIFIER = ROOT / "harbor" / "tests" / "verifier"
BASELINE = VERIFIER / "baseline_loom"
sys_path = ROOT / "harbor" / "tests" / "verifier"
import sys  # noqa: E402

if str(sys_path) not in sys.path:
    sys.path.insert(0, str(sys_path))
import hidden_spec  # noqa: E402


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    protected: dict[str, str] = {}
    for rel in hidden_spec.PROTECTED_FILES:
        path = STARTER / rel
        if not path.is_file():
            print(f"missing protected starter file: {rel}")
            return 1
        protected[rel] = sha256_file(path)
    manifest = {
        "task": hidden_spec.TASK_NAME,
        "protected": protected,
        "allowed": list(hidden_spec.ALLOWED_PATHS),
        "allowed_imports": list(hidden_spec.ALLOWED_IMPORTS),
        "forbidden_calls": list(hidden_spec.FORBIDDEN_CALLS),
    }
    (VERIFIER / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"manifest: {len(protected)} protected files -> harbor/tests/verifier/manifest.json")

    if BASELINE.exists():
        shutil.rmtree(BASELINE)
    shutil.copytree(
        STARTER / "loom",
        BASELINE,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print("baseline oracle synced: harbor/tests/verifier/baseline_loom/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
