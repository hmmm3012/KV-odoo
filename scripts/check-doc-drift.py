#!/usr/bin/env python3
"""Fail if AGENTS.md, docs, Cursor rules or the open work list point at missing repo paths."""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKTICK = re.compile(r"`([^`]+)`")

SOURCES = [
    REPO / "AGENTS.md",
    *(REPO / ".cursor/rules").glob("*.mdc"),
    *(REPO / "docs").glob("*.md"),  # not docs/archive: it describes the past
    REPO / "PROGRESS.md",
    REPO / "session-handoff.md",
    *(REPO / "custom").glob("*/AGENTS.md"),
]

# Paths that are allowed to be mentioned as future or external.
SKIP_EXACT = {
    "pyproject.toml",  # actually exists after phase 2
}


PLAN = re.compile(r"\bplans/[\w./-]+\.md\b")


def looks_like_repo_path(s: str) -> bool:
    if s.startswith(("docs/", ".cursor/", "custom/", "scripts/", "init.sh", "feature_list.json", "PROGRESS.md", "AGENTS.md", "session-handoff.md", "Makefile", "pyproject.toml", ".github/")):
        return True
    if s.endswith((".md", ".mdc", ".json", ".sh", ".py", ".xml", ".js", ".po", ".toml", ".yml", ".mjs")) and "/" in s:
        return True
    return False


def main():
    missing = []
    checked = 0
    for src in SOURCES:
        if not src.is_file():
            continue
        for raw in BACKTICK.findall(src.read_text(encoding="utf-8")):
            s = raw.strip()
            if s.startswith("custom/<module>"):
                for mod in ("hr_attendance_portal", "hr_employee_kv", "hr_department_access", "kv_hr_contract"):
                    p = REPO / s.replace("custom/<module>", f"custom/{mod}")
                    checked += 1
                    if not p.exists():
                        missing.append(f"{src.relative_to(REPO)}: {p.relative_to(REPO)}")
                continue
            if not looks_like_repo_path(s):
                continue
            # Absolute and environment-dependent paths in docs (e.g.
            # /home/debian1/..., $HOME/..., ~/...) are server-side references,
            # not files in this git tree.
            if s.startswith(("/", "~", "$", "http://", "https://")):
                continue
            checked += 1
            # A module's AGENTS.md names files relative to the module.
            if not (REPO / s).exists() and not (src.parent / s).exists():
                missing.append(f"{src.relative_to(REPO)}: {s}")
    # The work list is JSON without backticks; its plan files are what gets lost.
    for plan in PLAN.findall((REPO / "feature_list.json").read_text(encoding="utf-8")):
        checked += 1
        if not (REPO / plan).exists():
            missing.append(f"feature_list.json: {plan}")
    if not checked:
        missing.append("no paths found to check")
    print(f"check-doc-drift: checked {checked} paths")
    if missing:
        print("MISSING:")
        for item in missing:
            print(" -", item)
        sys.exit(1)
    print("check-doc-drift: OK")
    sys.exit(0)


if __name__ == "__main__":
    main()
