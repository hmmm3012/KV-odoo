#!/usr/bin/env python3
"""High-signal secret scan over tracked files (core odoo/ and addons/ excluded).

Catches private keys and common token formats. Low-signal patterns such as
"password =" are deliberately not matched: the harness .env files are
gitignored and test fixtures legitimately contain dummy values.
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
SKIP_PREFIXES = ("odoo/", "addons/", ".git/")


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
    for rel in tracked_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        path = REPO / rel
        try:
            if path.stat().st_size > 2_000_000:
                continue
            data = path.read_bytes()
        except OSError:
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
    print(f"check-secrets: scanned {scanned} tracked files")
    if findings:
        print("FINDINGS:")
        for item in findings:
            print(" -", item)
        return 1
    print("check-secrets: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())