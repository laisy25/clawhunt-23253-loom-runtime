#!/usr/bin/env python
"""Generate ``SHA256SUMS`` and ``evidence/MANIFEST.sha256`` for the LOOM package.

``SHA256SUMS`` lists every delivered file except itself, ``evidence/MANIFEST.sha256``
and the transient ``evidence/package_tests.txt`` (which is written after the
package tests run).  ``evidence/MANIFEST.sha256`` lists every file under
``evidence/`` except itself and ``package_tests.txt``.

Usage (from the repository root)::

    python scripts/make_sha256sums.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
IGNORE_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".venv", "venv"}
IGNORE_SUFFIXES = (".pyc", ".pyo")
EXCLUDE_TOP = {"SHA256SUMS"}
EXCLUDE_REL = {"evidence/MANIFEST.sha256", "evidence/package_tests.txt"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORE_DIRS for part in rel.parts):
            continue
        if path.suffix in IGNORE_SUFFIXES:
            continue
        files.append(path)
    return files


def main() -> int:
    evidence_lines: list[str] = []
    for path in iter_files(EVIDENCE):
        rel = path.relative_to(EVIDENCE).as_posix()
        if rel in ("MANIFEST.sha256", "package_tests.txt"):
            continue
        evidence_lines.append(f"{sha256_file(path)}  {rel}")
    (EVIDENCE / "MANIFEST.sha256").write_text(
        "\n".join(evidence_lines) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"evidence/MANIFEST.sha256: {len(evidence_lines)} files")

    sums_lines: list[str] = []
    for path in iter_files(ROOT):
        rel = path.relative_to(ROOT).as_posix()
        if rel in EXCLUDE_TOP or rel in EXCLUDE_REL:
            continue
        sums_lines.append(f"{sha256_file(path)}  {rel}")
    (ROOT / "SHA256SUMS").write_text(
        "\n".join(sums_lines) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"SHA256SUMS: {len(sums_lines)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
