"""AST-based code-quality checks for the LOOM rubric dimension D (10 points).

All checks run on the candidate's ``loom/**.py`` sources plus a few runtime
probes on the imported module.  Every check is pass/fail with a fixed weight;
the weights sum to 10.
"""

from __future__ import annotations

import ast
from typing import Any

CONTROL_FLOW = (
    ast.If,
    ast.For,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncFor,
    ast.AsyncWith,
)
if hasattr(ast, "Match"):  # Python 3.10+
    CONTROL_FLOW = CONTROL_FLOW + (ast.Match,)  # type: ignore[assignment]

CLEAN_NAMES = {"print", "eval", "exec", "compile", "__import__", "input", "breakpoint", "pdb"}
MARKER_RE = ("TODO", "FIXME", "XXX", "HACK")
PUBLIC_CLASSES = ("Runtime", "RuntimeConfig", "RuntimeStats", "TaskHandle", "Scope", "Channel")
PUBLIC_METHODS = {
    "Runtime": (
        "submit",
        "run",
        "run_until_idle",
        "create_scope",
        "stats",
        "trace",
        "trace_digest",
        "now",
        "now_us",
    ),
    "TaskHandle": ("id", "name", "scope", "status", "done", "cancelled", "cancel", "result", "exception"),
    "Scope": ("id", "name", "children", "done", "failed", "cancelled", "submit", "cancel", "join"),
    "Channel": ("capacity", "closed", "id", "qsize", "send", "recv", "close"),
}
MUTABLE_CALLS = {"list", "dict", "set", "deque", "defaultdict", "OrderedDict", "Counter"}


def _function_length(node: ast.AST) -> int:
    return int(getattr(node, "end_lineno", 0)) - int(getattr(node, "lineno", 0)) + 1


def _nesting_depth(node: ast.AST, current: int = 0) -> int:
    best = current
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        extra = 1 if isinstance(child, CONTROL_FLOW) else 0
        best = max(best, _nesting_depth(child, current + extra))
    return best


def _is_upper_constant(name: str) -> bool:
    stripped = name.lstrip("_")
    return bool(stripped) and stripped.upper() == stripped and any(ch.isalpha() for ch in stripped)


def _module_assignments(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    result: list[tuple[str, ast.AST]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    result.append((target.id, node.value))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            result.append((node.target.id, node.value))
    return result


def _is_mutable_container(value: ast.AST) -> bool:
    if isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        return value.func.id in MUTABLE_CALLS
    return False


def _class_methods(tree: ast.Module) -> dict[str, dict[str, ast.AST]]:
    found: dict[str, dict[str, ast.AST]] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods: dict[str, ast.AST] = {}
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods[item.name] = item
            found[node.name] = methods
    return found


def _check_api_surface(module: Any, trees: dict[str, ast.Module]) -> tuple[bool, str]:
    for name in PUBLIC_CLASSES:
        if not hasattr(module, name):
            return False, f"missing export {name}"
    for name in ("LoomError", "Cancelled", "ChannelClosed", "ScopeFailed", "DeadlockError", "TaskNotDone", "InvalidStateError"):
        if not hasattr(module, name):
            return False, f"missing export {name}"
    config = module.RuntimeConfig()
    try:
        config.trace = False  # type: ignore[misc]
    except Exception:  # noqa: BLE001 - expected FrozenInstanceError
        pass
    else:
        return False, "RuntimeConfig is mutable"
    stats = module.Runtime().stats()
    try:
        stats.tasks_submitted = 0  # type: ignore[misc]
    except Exception:  # noqa: BLE001 - expected FrozenInstanceError
        pass
    else:
        return False, "RuntimeStats is mutable"
    members = {member.value for member in module.TaskStatus}
    if members != {"pending", "running", "succeeded", "failed", "cancelled"}:
        return False, f"TaskStatus members are {sorted(members)}"

    class_defs: dict[str, ast.ClassDef] = {
        node.name: node for node in _all_classes(trees) if node.name in PUBLIC_CLASSES
    }
    for cls_name in PUBLIC_CLASSES:
        node = class_defs.get(cls_name)
        if node is None or not ast.get_docstring(node):
            return False, f"{cls_name} lacks a docstring"
        methods = _class_methods_for(node)
        for method_name in PUBLIC_METHODS.get(cls_name, ()):
            method = methods.get(method_name)
            if method is None:
                return False, f"{cls_name}.{method_name} is missing"
            if not ast.get_docstring(method):
                return False, f"{cls_name}.{method_name} lacks a docstring"
            is_property = any(
                isinstance(dec, ast.Name) and dec.id == "property" for dec in method.decorator_list
            )
            if not is_property and method.returns is None:
                return False, f"{cls_name}.{method_name} lacks a return annotation"
    return True, ""


def _all_classes(trees: dict[str, ast.Module]) -> list[ast.ClassDef]:
    classes: list[ast.ClassDef] = []
    for tree in trees.values():
        classes.extend(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef))
    return classes


def _class_methods_for(node: ast.ClassDef) -> dict[str, ast.AST]:
    methods: dict[str, ast.AST] = {}
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods[item.name] = item
    return methods


def run_quality_checks(sources: dict[str, str], module: Any) -> dict[str, Any]:
    """Run the code-quality checks and return a weighted score out of 10."""
    checks: list[dict[str, Any]] = []

    def add(name: str, weight: float, passed: bool, detail: str) -> None:
        checks.append(
            {"name": name, "weight": weight, "passed": bool(passed), "detail": detail}
        )

    trees: dict[str, ast.Module] = {}
    syntax_errors: list[str] = []
    for rel, text in sorted(sources.items()):
        try:
            trees[rel] = ast.parse(text)
        except SyntaxError as exc:
            syntax_errors.append(f"{rel}: {exc}")

    functions: list[tuple[str, ast.AST]] = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append((rel, node))

    # 1) function length <= 80 lines
    too_long = [
        f"{rel}:{node.name}({_function_length(node)})"
        for rel, node in functions
        if _function_length(node) > 80
    ]
    add("function_length", 2.0, not too_long, ", ".join(too_long[:5]))

    # 2) module length <= 900 lines
    long_modules = [
        f"{rel}({len(text.splitlines())})"
        for rel, text in sorted(sources.items())
        if len(text.splitlines()) > 900
    ]
    add("module_length", 1.0, not long_modules, ", ".join(long_modules[:5]))

    # 3) control-flow nesting <= 4
    deep = [
        f"{rel}:{node.name}({_nesting_depth(node)})"
        for rel, node in functions
        if _nesting_depth(node) > 4
    ]
    add("nesting_depth", 1.5, not deep, ", ".join(deep[:5]))

    # 4) clean code: no debug/exec/todo markers
    dirty: list[str] = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if name in CLEAN_NAMES:
                    dirty.append(f"{rel}:{node.lineno}:{name}()")
            elif isinstance(node, ast.Name) and node.id in CLEAN_NAMES:
                dirty.append(f"{rel}:{node.lineno}:{node.id}")
        for marker in MARKER_RE:
            if marker in sources[rel]:
                dirty.append(f"{rel}:{marker}")
    add("clean_code", 1.5, not dirty, ", ".join(sorted(set(dirty))[:6]))

    # 5) exception hygiene: no bare except, no swallowed Exception/BaseException
    bad_except: list[str] = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if node.type is None:
                    bad_except.append(f"{rel}:{node.lineno}:bare")
                body = node.body
                only_pass = len(body) == 1 and isinstance(body[0], ast.Pass)
                only_ellipsis = (
                    len(body) == 1
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and body[0].value.value is Ellipsis
                )
                type_name = None
                if isinstance(node.type, ast.Name):
                    type_name = node.type.id
                if (only_pass or only_ellipsis) and type_name in (None, "Exception", "BaseException"):
                    bad_except.append(f"{rel}:{node.lineno}:swallowed-{type_name or 'bare'}")
    add("exception_hygiene", 1.0, not bad_except, ", ".join(sorted(set(bad_except))[:6]))

    # 6) public API docs, annotations, frozen config/stats, enum
    try:
        api_ok, api_detail = _check_api_surface(module, trees)
    except Exception as exc:  # noqa: BLE001 - reported as a failed check
        api_ok, api_detail = False, f"{type(exc).__name__}: {exc}"
    if api_ok and syntax_errors:
        api_ok, api_detail = False, "; ".join(syntax_errors[:3])
    add("api_docs_types", 2.0, api_ok, api_detail)

    # 7) no global mutable state
    global_issues: list[str] = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Global):
                global_issues.append(f"{rel}:{node.lineno}:global {', '.join(node.names)}")
        for name, value in _module_assignments(tree):
            if name == "__all__" or _is_upper_constant(name):
                continue
            if _is_mutable_container(value):
                global_issues.append(f"{rel}:{name}")
    add("no_global_state", 1.0, not global_issues, ", ".join(global_issues[:6]))

    score = round(sum(item["weight"] for item in checks if item["passed"]), 2)
    return {"score": score, "max": 10.0, "checks": checks, "syntax_errors": syntax_errors}
