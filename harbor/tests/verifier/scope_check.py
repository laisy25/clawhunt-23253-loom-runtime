"""Scope, import and forbidden-call checks for the LOOM verifier.

The candidate may only modify ``loom/**.py`` and add ``tests/test_optimized.py``;
every protected file must keep its SHA-256, no out-of-scope files may appear,
and ``loom/`` may only import whitelisted standard-library modules and must not
call file/network/dynamic-execution builtins.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Any

IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "venv",
}
IGNORE_SUFFIXES = (".pyc", ".pyo")


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_files(root: Path) -> list[Path]:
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


def _is_allowed(rel: str) -> bool:
    if rel == "tests/test_optimized.py":
        return True
    if rel.startswith("loom/") and rel.endswith(".py"):
        return True
    return False


def _module_name(node: ast.AST) -> str:
    if isinstance(node, ast.Import):
        return ",".join(alias.name for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        return node.module or ""
    return ""


def _check_imports(sources: dict[str, str], allowed: tuple[str, ...]) -> list[str]:
    violations: list[str] = []
    for rel, text in sorted(sources.items()):
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            violations.append(f"{rel}: syntax error: {exc}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed:
                        violations.append(f"{rel}:{node.lineno}: forbidden import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                top = (node.module or "").split(".")[0]
                if top not in allowed:
                    violations.append(
                        f"{rel}:{node.lineno}: forbidden import from {node.module}"
                    )
    return violations


def _check_calls(sources: dict[str, str], forbidden: tuple[str, ...]) -> list[str]:
    violations: list[str] = []
    for rel, text in sorted(sources.items()):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = None
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                if name in forbidden:
                    violations.append(f"{rel}:{node.lineno}: forbidden call {name}()")
            elif isinstance(node, ast.Name) and node.id in ("__builtins__",):
                violations.append(f"{rel}:{node.lineno}: forbidden name __builtins__")
    return violations


def check_scope(submission: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Check protected files, allowed paths, imports and forbidden calls."""
    protected: dict[str, str] = manifest.get("protected", {})
    allowed_imports = tuple(manifest.get("allowed_imports", ()))
    forbidden_calls = tuple(manifest.get("forbidden_calls", ()))
    violations: list[str] = []
    extra: list[str] = []
    present: list[str] = []

    for rel, digest in sorted(protected.items()):
        path = submission / rel
        if not path.is_file():
            violations.append(f"protected file missing: {rel}")
            continue
        actual = sha256_file(path)
        if actual != digest:
            violations.append(f"protected file modified: {rel}")

    sources: dict[str, str] = {}
    for path in _iter_files(submission):
        rel = path.relative_to(submission).as_posix()
        present.append(rel)
        if rel in protected:
            continue
        if rel == "tests/test_optimized.py":
            continue
        if _is_allowed(rel):
            try:
                sources[rel] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                violations.append(f"{rel}: cannot read: {exc}")
            continue
        extra.append(rel)

    if extra:
        violations.append(f"out-of-scope files: {sorted(extra)}")
    if "loom/__init__.py" not in present:
        violations.append("loom/__init__.py is missing")
    if "tests/test_public.py" not in present:
        violations.append("tests/test_public.py is missing")
    violations.extend(_check_imports(sources, allowed_imports))
    violations.extend(_check_calls(sources, forbidden_calls))

    return {
        "ok": not violations,
        "violations": violations,
        "extra_files": sorted(extra),
        "source_files": sorted(sources),
        "protected_checked": len(protected),
        "allowed": list(manifest.get("allowed", ())),
    }
