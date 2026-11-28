#!/usr/bin/env python3
"""Enforce Odoo 19 / safety invariants for the Kiến Việt custom tree.

Scans custom/ and scripts/ (plus git status for core edits). Exit 1 on violations.
Each finding includes a hint on how to fix it.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

GENDER_ALLOW = {
    "id_card_qr.py",
    "id_card_ocr.py",
    "intro_letter_pdf.py",
    "intro_letter_odt.py",
    "intro_letter_docx.py",
    "intro_letter_wizard.py",
    "test_id_card_qr.py",
    "test_id_card_ocr.py",
    "test_intro_letter_templates.py",
}

HR_CONTRACT_CODE = re.compile(
    r"""(?x)
    env\[\s*['"]hr\.contract(?:\.[^'"]+)?['"]\s*\]
    | _inherit\s*=\s*['"]hr\.contract(?:\.[^'"]+)?['"]
    | _name\s*=\s*['"]hr\.contract(?:\.[^'"]+)?['"]
    | request\.env\[\s*['"]hr\.contract
    """
)
SQL_CONSTRAINTS = re.compile(r"\b_sql_constraints\b")
TYPE_JSON = re.compile(r"""type\s*=\s*['"]json['"]""")
GENDER_FIELD = re.compile(
    r"""(?x)
    gender\s*=\s*fields\.
    | \.gender\s*=
    | write\(\s*\{[^}]*['"]gender['"]
    | create\(\s*\{[^}]*['"]gender['"]
    """
)
PROD_HOST = re.compile(
    r"hrmkienviet\.ddns\.net|/home/debian1/KV-odoo(?:-staging)?(?:/|$)"
)
# Mentions that are clearly prohibitions are allowed.
PROD_ALLOW_LINE = re.compile(
    r"(CẤM|cấm|do not|Don't|khong dung|không đụng|MUST not|must not|REFUSE|production or Odoo 18)",
    re.I,
)

findings: list[str] = []
warnings: list[str] = []

ORMCACHE_DECORATOR = re.compile(r"@tools\.ormcache(?:_context)?\s*\(")
GROUPS_ID = re.compile(r"\bgroups_id\b")
SUPER_VISIBLE = re.compile(r"super\(\)\._visible_menu_ids\s*\(")
SET_SUPER_VISIBLE = re.compile(
    r"set\s*\(\s*super\(\)\._visible_menu_ids\s*\("
)
VISIBLE_MUTATION = re.compile(
    r"""(?x)
    ^\s*visible\s*[-+|]=
    | \bvisible\.(?:add|discard|remove|update)\s*\(
    | super\(\)\._visible_menu_ids\s*\([^)]*\)\s*\.(?:add|discard)
    """
)


def add(path: Path, lineno: int, msg: str, hint: str):
    rel = path
    try:
        rel = path.relative_to(REPO)
    except ValueError:
        pass
    findings.append(f"{rel}:{lineno}: {msg}\n    hint: {hint}")


def warn(path: Path, lineno: int, msg: str, hint: str):
    rel = path
    try:
        rel = path.relative_to(REPO)
    except ValueError:
        pass
    warnings.append(f"{rel}:{lineno}: {msg}\n    hint: {hint}")


def iter_files(roots: list[Path], suffixes: tuple[str, ...]):
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            if root.suffix in suffixes or root.name in {"Makefile", "init.sh"}:
                yield root
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            if any(part in {".git", "__pycache__", ".venv", "node_modules"} for part in p.parts):
                continue
            if p.suffix in suffixes or p.name in {"Makefile", "init.sh"}:
                yield p


def scan_python(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    allowed_gender = path.name in GENDER_ALLOW
    for i, line in enumerate(lines, 1):
        stripped = line.split("#", 1)[0]
        if HR_CONTRACT_CODE.search(stripped):
            add(
                path,
                i,
                "uses hr.contract",
                "Odoo 19 merged hr.contract into hr.version; inherit or search hr.version instead.",
            )
        if SQL_CONSTRAINTS.search(stripped):
            add(
                path,
                i,
                "uses _sql_constraints",
                "Declare models.Constraint on the model instead of _sql_constraints.",
            )
        if TYPE_JSON.search(stripped):
            add(
                path,
                i,
                'HTTP route type="json"',
                'Use type="jsonrpc" (type="json" was removed).',
            )
        if not allowed_gender and GENDER_FIELD.search(stripped):
            add(
                path,
                i,
                "writes or declares employee field gender",
                'Odoo 19 renamed hr.employee.gender to sex. Parsers may keep an internal dict key "gender" and map it in _id_card_fields().',
            )


def scan_menu_ir_ui(path: Path):
    """Odoo 19 menu overrides: ormcache keys and frozenset safety."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if "_visible_menu_ids" not in text and "ormcache" not in text:
        return
    lines = text.splitlines()
    uses_set_wrapper = any(SET_SUPER_VISIBLE.search(line) for line in lines)
    in_ormcache = False
    for i, line in enumerate(lines, 1):
        if ORMCACHE_DECORATOR.search(line):
            in_ormcache = True
        if in_ormcache and line.strip().startswith("def "):
            in_ormcache = False
        if in_ormcache and GROUPS_ID.search(line):
            add(
                path,
                i,
                "menu ormcache mentions groups_id",
                "Odoo 19 uses env.user._get_group_ids(); ormcache keys must use "
                'frozenset(self.env.user._get_group_ids()), not groups_id.',
            )
        if SUPER_VISIBLE.search(line) and not SET_SUPER_VISIBLE.search(line):
            if re.search(r"=\s*super\(\)\._visible_menu_ids", line):
                warn(
                    path,
                    i,
                    "assigns super()._visible_menu_ids without set(...)",
                    "super()._visible_menu_ids returns a frozenset; wrap with "
                    "visible = set(super()._visible_menu_ids(debug=debug)) before mutating.",
                )
        if VISIBLE_MUTATION.search(line) and SUPER_VISIBLE.search(text):
            if not uses_set_wrapper:
                warn(
                    path,
                    i,
                    "may mutate frozenset from _visible_menu_ids",
                    "Copy super() into a set() before .add, -=, |=, or similar updates.",
                )
                break


def scan_scripts(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        if not PROD_HOST.search(line):
            continue
        if PROD_ALLOW_LINE.search(line):
            continue
        # comments that only document the forbidden target in a refuse/case path
        if "KV-odoo" in line and any(k in line for k in ("case ", "REFUSE", "CẤM", "cấm", "compose `kv-odoo`", "project `kv-odoo`")):
            continue
        add(
            path,
            i,
            "script mentions production or Odoo 18 staging path/hostname",
            "Keep production hostnames out of executable scripts except in explicit refuse/guard clauses. Do not call compose project kv-odoo or kv-odoo-staging.",
        )


def scan_git():
    try:
        out = subprocess.check_output(
            ["git", "status", "--porcelain", "-uall", "--", "odoo", "addons"],
            cwd=REPO,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return
    for line in out.splitlines():
        if not line.strip():
            continue
        findings.append(
            f"git: {line}\n    hint: Do not modify core odoo/ or addons/. Keep changes in custom/ and scripts/."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=None)
    args = parser.parse_args()
    repo = (args.repo or Path(__file__).resolve().parent.parent).resolve()
    # Bind for helpers that read the module-level REPO
    globals()["REPO"] = repo

    # Language/API invariants apply to product code in custom/.
    # The linter itself mentions forbidden tokens in regexes and must not self-flag.
    py_roots = [REPO / "custom"]
    for p in iter_files(py_roots, (".py",)):
        scan_python(p)
        if p.name == "ir_ui_menu.py":
            scan_menu_ir_ui(p)
    script_roots = [REPO / "scripts", REPO / "init.sh", REPO / "Makefile"]
    for p in iter_files(script_roots, (".sh", ".py", ".mjs", ".sql", ".yml")):
        scan_scripts(p)
    scan_git()

    if warnings:
        print(f"check-odoo19-invariants: {len(warnings)} warning(s)", file=sys.stderr)
        print("\n".join(warnings), file=sys.stderr)
    if findings:
        print(f"check-odoo19-invariants: {len(findings)} violation(s)")
        print("\n".join(findings))
        sys.exit(1)
    print("check-odoo19-invariants: OK")
    sys.exit(0)


if __name__ == "__main__":
    main()
