#!/usr/bin/env python3
"""Fail when code a pull request adds or edits doesn't say what it is for.

Usage:
    python3 scripts/check_docs.py [--base origin/beta]   # what this branch touched
    python3 scripts/check_docs.py --all [paths...]       # everything, for backfill work

A file, class or function needs a docstring (Python) or a /** */ comment
(TypeScript) once a pull request adds or changes any line inside it. Untouched
code is left alone, so the rule tightens as the codebase is edited instead of
blocking every PR on the existing backlog.

What must be documented:
- Python under backend/: each module, class and module- or class-level
  function. Exempt: test_* functions in backend/tests (their names describe
  them), dunder methods (the class docstring covers construction), nested
  Config/Meta classes, nested functions and Alembic migrations.
- TypeScript under frontend/src and e2e/: each file's opening comment, and each
  module-level function, component and hook. Handlers inside a component are
  exempt; why-comments for them are a review item, not a CI rule.

A comment of fewer than three words doesn't count, so "TODO" or "Helper." can't
satisfy the check.
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import warnings
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PY_ROOTS = ("backend/", "scripts/")
PY_SKIP = ("backend/alembic/versions/",)
TS_ROOTS = ("frontend/src/", "e2e/")
TS_SKIP = ("node_modules/", ".d.ts")
EXEMPT_NESTED_CLASSES = {"Config", "Meta"}


def git(*args: str) -> str:
    """Run git in the repository root and return its output."""
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True, text=True).stdout


def changed_lines(base: str) -> dict[str, set[int]]:
    """Map each file this branch changed since it left ``base`` to the line numbers it added or edited."""
    diff = git("diff", "-U0", "-M", "--diff-filter=ACMR", f"{base}...HEAD")
    lines: dict[str, set[int]] = defaultdict(set)
    current = None
    for row in diff.splitlines():
        if row.startswith("+++ "):
            current = row[6:] if row != "+++ /dev/null" else None
        elif row.startswith("@@") and current:
            start, _, count = re.search(r"\+(\d+)(,(\d+))?", row).groups()
            start, count = int(start), int(count) if count is not None else 1
            lines[current].update(range(start, start + count))
    return lines


def wordy(text: str | None) -> bool:
    """Whether a docstring or comment says something, rather than being empty or a one-word marker."""
    return bool(text) and len(text.split()) >= 3


def is_python(path: str) -> bool:
    """Whether the check applies to this Python file."""
    return path.endswith(".py") and path.startswith(PY_ROOTS) and not path.startswith(PY_SKIP)


def is_typescript(path: str) -> bool:
    """Whether the check applies to this TypeScript file."""
    return path.endswith((".ts", ".tsx")) and path.startswith(TS_ROOTS) and not any(s in path for s in TS_SKIP)


def python_findings(path: str, source: str, touched: set[int] | None) -> list[tuple[int, str]]:
    """Undocumented module, classes and functions in a Python file; ``touched=None`` checks the whole file."""
    with warnings.catch_warnings():
        # Escape-sequence warnings in data files (the Sysmex catalog) are not this check's business.
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source, filename=path)
    is_test = "/tests/" in path or Path(path).name.startswith("test_")
    hit = (lambda a, b: True) if touched is None else (lambda a, b: any(a <= n <= b for n in touched))
    findings = []
    # A branch that only deleted lines from a file leaves ``touched`` empty, and owes it nothing.
    if tree.body and touched != set() and not wordy(ast.get_docstring(tree)):
        findings.append((1, "module has no docstring saying what it is for"))

    def visit(body, in_class: bool) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                exempt = in_class and node.name in EXEMPT_NESTED_CLASSES
                if not exempt and hit(start, node.end_lineno) and not wordy(ast.get_docstring(node)):
                    findings.append((node.lineno, f"class {node.name} has no docstring"))
                visit(node.body, in_class=True)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                exempt = (is_test and node.name.startswith("test_")) or (
                    node.name.startswith("__") and node.name.endswith("__")
                )
                if not exempt and hit(start, node.end_lineno) and not wordy(ast.get_docstring(node)):
                    findings.append((node.lineno, f"function {node.name} has no docstring"))

    visit(tree.body, in_class=False)
    return findings


def typescript_findings(paths: list[str], touched: dict[str, set[int]] | None) -> dict[str, list[tuple[int, str]]]:
    """Undocumented files and module-level functions in TypeScript files, read with the TypeScript compiler."""
    if not paths:
        return {}
    out = subprocess.run(
        ["node", str(REPO / "scripts" / "list_ts_functions.mjs"), *paths],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout
    findings: dict[str, list[tuple[int, str]]] = {}
    for entry in json.loads(out):
        lines = None if touched is None else touched[entry["file"]]
        hit = (lambda a, b: True) if lines is None else (lambda a, b: any(a <= n <= b for n in lines))
        file_findings = []
        if entry["hasCode"] and not entry["header"]:
            file_findings.append((1, "file has no opening comment saying what it is for"))
        for fn in entry["functions"]:
            if hit(*fn["lines"]) and not fn["documented"]:
                file_findings.append((fn["lines"][0], f"{fn['name']} has no /** */ comment"))
        findings[entry["file"]] = file_findings
    return findings


def main() -> int:
    """Run the check and print each finding, as a GitHub annotation when running in Actions."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="origin/beta", help="branch the PR merges into (default origin/beta)")
    parser.add_argument("--all", action="store_true", help="check whole files instead of only changed code")
    parser.add_argument("paths", nargs="*", help="with --all, limit the check to these files or folders")
    args = parser.parse_args()

    if args.all:
        tracked = git("ls-files", *args.paths).splitlines()
        touched = None
    else:
        touched = changed_lines(args.base)
        tracked = list(touched)

    findings: dict[str, list[tuple[int, str]]] = {}
    for path in tracked:
        if is_python(path):
            source = (REPO / path).read_text()
            findings[path] = python_findings(path, source, None if touched is None else touched[path])
    ts_paths = [p for p in tracked if is_typescript(p)]
    findings.update(typescript_findings(ts_paths, touched))

    total = 0
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for path, items in sorted(findings.items()):
        for line, message in sorted(items):
            total += 1
            print(f"::error file={path},line={line}::{message}" if annotate else f"{path}:{line}: {message}")
    if total:
        print(
            f"\n{total} place(s) need a comment saying what the code is for and why. "
            "Say what a reader can't see from the code itself: its purpose, the lab or business rule behind it, "
            "and anything surprising. Don't restate the code. See docs/ENGINEERING.md, Comments and docstrings."
        )
        return 1
    print("Every file, class and function checked is documented.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
