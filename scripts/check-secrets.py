#!/usr/bin/env python3
"""High-signal secret scan over tracked files (core odoo/ and addons/ excluded).

Catches private keys, common token formats, and passwords written into config
files (admin_passwd, db_password, POSTGRES_PASSWORD, ...). In config files only an
empty value, a variable or a clear placeholder is accepted. Code is not checked
for "password =": test fixtures legitimately contain dummy values.

Only the file, line and setting name are printed, never the value.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "OpenAI-style key": re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
}
CONFIG_SUFFIXES = (".conf", ".cfg", ".ini", ".env", ".yml", ".yaml", ".toml", ".template", ".example", ".service")
SETTING = re.compile(
    r"""^\s*(?:-\s+|Environment=|export\s+)?["']?
    (?P<name>[A-Za-z0-9_.-]*(?:passwd|password|secret|api_key|token))["']?
    \s*[:=]\s*(?P<value>.*?)\s*$""",
    re.I | re.X,
)
PLACEHOLDER = re.compile(
    r"""(?: | \$\{?.* | \{\{.* | <.*> | false | none | null
    | change[-_ ]?me | placeholder | example | x{3,} | \*{3,} )""",
    re.I | re.X,
)
SKIP_PREFIXES = ("odoo/", "addons/", ".git/")


def config_passwords(rel: str, text: str) -> list[str]:
    name = rel.rsplit("/", 1)[-1]
    if not (name.endswith(CONFIG_SUFFIXES) or name.startswith(".env")):
        return []
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        match = SETTING.match(line)
        if not match:
            continue
        value = re.split(r"\s[#;]", match["value"], maxsplit=1)[0].strip().strip("\"'")
        if not PLACEHOLDER.fullmatch(value):
            found.append(f"{rel}:{number}: {match['name']} has a value; use a placeholder or a variable")
    return found


def tracked_files() -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "-z"], cwd=REPO, text=True
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [p for p in out.split("\0") if p]


def main() -> int:
    findings: list[str] = []
    scanned = 0
    unread = 0
    for rel in tracked_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        path = REPO / rel
        try:
            if path.stat().st_size > 2_000_000:
                continue
            data = path.read_bytes()
        except OSError:
            unread += 1  # not in a sparse checkout, or a broken link
            continue
        if b"\0" in data[:4096]:
            continue
        scanned += 1
        text = data.decode("utf-8", errors="replace")
        for label, pattern in PATTERNS.items():
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{rel}:{line}: {label}")
        findings.extend(config_passwords(rel, text))
    print(f"check-secrets: scanned {scanned} tracked files")
    if unread:
        print(f"check-secrets: NOT CHECKED: {unread} tracked files are not in this checkout")
    if not scanned:
        print("check-secrets: FAIL, nothing was scanned")
        return 1
    if findings:
        print("FINDINGS:")
        for item in findings:
            print(" -", item)
        return 1
    print("check-secrets: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())