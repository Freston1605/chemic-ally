#!/usr/bin/env python3
"""Enforce class-based Django tests under ``tests/**/*.py``.

AGENTS.md requires pytest-discovered tests to live on Django
``SimpleTestCase`` / ``TestCase`` classes rather than module-level pytest
functions or ``pytest.mark.parametrize`` decorators. The nine legacy
``tests/hplc_simulator`` modules that predate the rule are frozen in
``LEGACY_PYTEST_STYLE_FILES`` so their existing tests keep running while
every other module is held to the class-based convention.

Usage: ``python3 scripts/check_test_style.py [PROJECT_ROOT]``
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

LEGACY_PYTEST_STYLE_FILES = frozenset(
    {
        "tests/hplc_simulator/test_result_token.py",
        "tests/hplc_simulator/test_score_integrity.py",
        "tests/hplc_simulator/test_server_authoritative_score.py",
        "tests/hplc_simulator/test_signing.py",
        "tests/hplc_simulator/test_throttle_behavior.py",
        "tests/hplc_simulator/test_throttle_burst.py",
        "tests/hplc_simulator/test_throttle_cache_dependency.py",
        "tests/hplc_simulator/test_throttle_config.py",
        "tests/hplc_simulator/test_throttle_disabled_in_suite.py",
    }
)


def _decorator_name(node: ast.expr) -> str:
    """Return the dotted name of a decorator expression, or ``""``."""
    target = node.func if isinstance(node, ast.Call) else node
    parts: list[str] = []
    while isinstance(target, ast.Attribute):
        parts.append(target.attr)
        target = target.value
    if not isinstance(target, ast.Name):
        return ""
    parts.append(target.id)
    return ".".join(reversed(parts))


def _is_parametrize_decorator(node: ast.expr) -> bool:
    name = _decorator_name(node)
    return name in {"pytest.mark.parametrize", "mark.parametrize"} or (
        name.endswith(".mark.parametrize")
    )


def _module_test_functions(
    tree: ast.Module,
) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]


def _parametrize_decorators(tree: ast.Module) -> list[ast.expr]:
    decorators: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            for decorator in node.decorator_list:
                if _is_parametrize_decorator(decorator):
                    decorators.append(decorator)
    return decorators


def check_source(source: str, display_path: str) -> list[str]:
    """Return human-readable violations for one test module source."""
    try:
        tree = ast.parse(source, filename=display_path)
    except SyntaxError as exc:
        return [
            f"{display_path}:{exc.lineno or 1}: syntax error: "
            f"{exc.msg or 'invalid syntax'}"
        ]
    violations: list[str] = []
    for node in _module_test_functions(tree):
        violations.append(
            f"{display_path}:{node.lineno}: module-level test function "
            f"{node.name!r} is not allowed; move it onto a Django test class"
        )
    for decorator in _parametrize_decorators(tree):
        violations.append(
            f"{display_path}:{decorator.lineno}: pytest.mark.parametrize "
            "decorator is not allowed; use subTest loops in a Django test "
            "class"
        )
    return violations


def find_violations(root: Path = REPO_ROOT) -> list[str]:
    """Return test-style violations for non-legacy ``tests/**/*.py`` files."""
    tests_root = root / "tests"
    violations: list[str] = []
    if not tests_root.is_dir():
        return violations
    for path in sorted(tests_root.rglob("*.py")):
        relative_path = path.relative_to(root).as_posix()
        if relative_path in LEGACY_PYTEST_STYLE_FILES:
            continue
        violations.extend(
            check_source(path.read_text(encoding="utf-8"), relative_path)
        )
    return violations


def main(argv: list[str]) -> int:
    if len(argv) > 2:
        print(
            "usage: check_test_style.py [PROJECT_ROOT]",
            file=sys.stderr,
        )
        return 2
    root = Path(argv[1]).resolve() if len(argv) == 2 else REPO_ROOT
    violations = find_violations(root)
    if not violations:
        return 0
    print(
        "test style guard: tests must be class-based Django test methods "
        "(no module-level test functions or pytest.mark.parametrize):",
        file=sys.stderr,
    )
    for violation in violations:
        print(f"  {violation}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
