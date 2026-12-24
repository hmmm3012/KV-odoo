#!/usr/bin/env python3
"""Small helpers shared by agent-verify.sh and local-verify.sh.

  odoo_tests.py deps <custom-root> <modules>      modules + their custom dependencies, comma separated
  odoo_tests.py core-deps <custom-root> <modules> the Odoo modules those depend on, comma separated
  odoo_tests.py all <custom-root>                 every custom module, dependencies first
  odoo_tests.py result <log>                      print the test totals; exit 1 unless tests ran and passed
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

RESULT = re.compile(r"odoo\.tests\.result: (\d+) failed, (\d+) error\(s\) of (\d+) tests")
FAILURE = re.compile(r"odoo\.addons\.\S*: (?:FAIL|ERROR): ")


def split_deps(root: Path, modules: str) -> tuple[list[str], list[str]]:
    custom: list[str] = []
    core: set[str] = set()

    def visit(name: str) -> None:
        if name in custom:
            return
        manifest = root / name / "__manifest__.py"
        if not manifest.is_file():
            core.add(name)
            return
        for dep in ast.literal_eval(manifest.read_text(encoding="utf-8")).get("depends", []):
            visit(dep)
        if name not in custom:
            custom.append(name)  # after its own dependencies

    for module in modules.split(","):
        if not (root / module / "__manifest__.py").is_file():
            raise SystemExit(f"no module {module} in {root}")
        visit(module)
    return custom, sorted(core)


def check_result(log: str) -> tuple[bool, str]:
    totals = [tuple(map(int, m)) for m in RESULT.findall(log)]
    if not totals:
        return False, "no test result line in the log: the tests did not run to the end"
    failed, errors, ran = (sum(column) for column in zip(*totals))
    summary = f"{ran} tests, {failed} failed, {errors} errors"
    if not ran:
        return False, f"{summary}: nothing was tested (is the module installed, and are its test files imported?)"
    if failed or errors or FAILURE.search(log):
        return False, summary
    return True, summary


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] in ("deps", "core-deps"):
        custom, core = split_deps(Path(argv[1]), argv[2])
        print(",".join(custom if argv[0] == "deps" else core))
        return 0
    if len(argv) == 2 and argv[0] == "all":
        root = Path(argv[1])
        names: list[str] = []
        for manifest in sorted(root.glob("*/__manifest__.py")):
            names += [name for name in split_deps(root, manifest.parent.name)[0] if name not in names]
        print(",".join(names))
        return 0
    if len(argv) == 2 and argv[0] == "result":
        ok, summary = check_result(Path(argv[1]).read_text(encoding="utf-8", errors="replace"))
        print(summary)
        return 0 if ok else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
