#!/usr/bin/env python3
"""Fail on obvious Vietnamese i18n gaps in custom modules (--warn only reports them)."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MSGID = re.compile(r'^msgid "(.+)"\s*$', re.M)
EMPTY = re.compile(r'^msgid "(.+)"[ \t]*\nmsgstr ""[ \t]*$(?!\n")', re.M)


# Modules that need no vi.po.
OPTIONAL = {
    "kv_locale",  # a locale module (date formats), not a translated UI
    "hr_attendance_kpi",  # its source texts are already Vietnamese
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--warn", action="store_true", help="report gaps but exit 0")
    args = parser.parse_args()
    modules = sorted(
        p.name
        for p in (REPO / "custom").iterdir()
        if p.is_dir() and (p / "__manifest__.py").is_file()
    )
    issues = []
    for mod in modules:
        po = REPO / "custom" / mod / "i18n" / "vi.po"
        if not po.is_file():
            if mod not in OPTIONAL:
                issues.append(f"{mod}: no i18n/vi.po")
            continue
        text = po.read_text(encoding="utf-8", errors="replace")
        empty = [m.group(1) for m in EMPTY.finditer(text) if m.group(1)]
        if empty:
            issues.append(f"{mod}: {len(empty)} empty msgstr in vi.po (first: {empty[0][:80]})")
    print("check-i18n-vi:")
    if not issues:
        print("  no gaps found")
    else:
        for i in issues:
            print("  -", i)
    if not modules:
        print("  no custom modules found")
        sys.exit(1)
    sys.exit(1 if issues and not args.warn else 0)


if __name__ == "__main__":
    main()
