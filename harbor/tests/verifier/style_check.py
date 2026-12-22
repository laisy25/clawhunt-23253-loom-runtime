"""Style checks for the LOOM rubric dimension G (5 points).

Five independent pass/fail items (line width, whitespace hygiene, module
docstrings, naming, import layout); each is worth 1 point.
"""

from __future__ import annotations

import ast
import re
from typing import Any

LINE_LIMIT = 100
FUNC_RE = re.compile(r"^(?:__[a-z0-9_]+__|_?[a-z][a-z0-9_]*)$")
CLASS_RE = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")


def run_style_checks(sources: dict[str, str]) -> dict[str, Any]:
    """Run the convention checks and return a score out of 5."""
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    long_lines: list[str] = []
    for rel, text in sorted(sources.items()):
        for lineno, line in enumerate(text.splitlines(), start=1):
            if len(line) > LINE_LIMIT:
                long_lines.append(f"{rel}:{lineno}({len(line)})")
    add("line_length", not long_lines, ", ".join(long_lines[:5]))

    whitespace: list[str] = []
    for rel, text in sorted(sources.items()):
        if "\t" in text:
            whitespace.append(f"{rel}:tab")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if line != line.rstrip():
                whitespace.append(f"{rel}:{lineno}:trailing")
        if text and not text.endswith("\n"):
            whitespace.append(f"{rel}:no-final-newline")
    add("whitespace", not whitespace, ", ".join(whitespace[:5]))

    missing_docs: list[str] = []
    naming: list[str] = []
    import_issues: list[str] = []
    for rel, text in sorted(sources.items()):
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            import_issues.append(f"{rel}: syntax error {exc}")
            continue
        if not ast.get_docstring(tree):
            missing_docs.append(rel)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not FUNC_RE.match(node.name):
                    naming.append(f"{rel}:{node.name}")
            elif isinstance(node, ast.ClassDef):
                if not CLASS_RE.match(node.name):
                    naming.append(f"{rel}:{node.name}")
        seen_non_import = False
        for node in tree.body:
            is_import = isinstance(node, (ast.Import, ast.ImportFrom))
            is_docstring = (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
                and node is tree.body[0]
            )
            if is_import:
                if seen_non_import:
                    import_issues.append(f"{rel}:{node.lineno}:import-after-code")
                if isinstance(node, ast.ImportFrom):
                    if any(alias.name == "*" for alias in node.names):
                        import_issues.append(f"{rel}:{node.lineno}:wildcard-import")
            elif not is_docstring:
                seen_non_import = True
    add("module_docstrings", not missing_docs, ", ".join(missing_docs[:5]))
    add("naming", not naming, ", ".join(naming[:6]))
    add("imports", not import_issues, ", ".join(import_issues[:6]))

    score = round(sum(1.0 for item in checks if item["passed"]), 2)
    return {"score": score, "max": 5.0, "checks": checks}
