#!/usr/bin/env python3
"""Fail when a custom module is missing from the harness module map.

The map is AGENTS.md (short map) and docs/ARCHITECTURE.md (detail). This
prevents the "docs say 4 modules, the tree has 8" drift.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CUSTOM = REPO / "custom"
DOCS = ("AGENTS.md", "docs/ARCHITECTURE.md")
MODULE_RE = re.compile(r"\bcustom/([A-Za-z0-9_]+)\b")


def main() -> int:
    modules = sorted(
        p.name for p in CUSTOM.iterdir() if p.is_dir() and (p / "__manifest__.py").is_file()
    )
    if not modules:
        print("check-module-map: no custom modules found", file=sys.stderr)
        return 1

    errors: list[str] = []
    for doc in DOCS:
        path = REPO / doc
        if not path.is_file():
            errors.append(f"{doc}: missing")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for module in modules:
            if f"custom/{module}" not in text and f"`{module}`" not in text:
                errors.append(f"{doc}: module '{module}' is not documented")
        for match in MODULE_RE.finditer(text):
            name = match.group(1)
            if name not in modules:
                errors.append(f"{doc}: references unknown module custom/{name}")

    print(f"check-module-map: {len(modules)} modules x {len(DOCS)} docs")
    if errors:
        print("VIOLATIONS:")
        for error in errors:
            print(" -", error)
        return 1
    print("check-module-map: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())