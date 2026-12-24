#!/usr/bin/env python3
"""Fail if a custom test file is never loaded.

Odoo loads only what tests/__init__.py imports; a test_*.py that is not imported
there is skipped without a word.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def imported_names(init: Path) -> set[str]:
    names: set[str] = set()
    if init.is_file():
        for node in ast.parse(init.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                if node.module:
                    names.add(node.module.split(".")[0])
                else:
                    names.update(alias.name for alias in node.names)
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--custom-root", type=Path, default=REPO / "custom")
    root = parser.parse_args().custom_root

    files = sorted(root.glob("*/tests/test_*.py"))
    missing = [f for f in files if f.stem not in imported_names(f.parent / "__init__.py")]
    print(f"check-test-imports: {len(files)} test files")
    if not files:
        print(f"check-test-imports: no test files under {root}")
        return 1
    for path in missing:
        print(f" - {path.relative_to(root)} is not imported in tests/__init__.py, so it never runs")
    if missing:
        return 1
    print("check-test-imports: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
