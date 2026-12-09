#!/usr/bin/env python3
"""Validate feature_list.json against its own declared rules.

Fails when the state of record contradicts itself:
  - more than one feature is in_progress (WIP=1)
  - passes=true without evidence
  - evidence without a timestamp or without commands
  - status=passing without passes=true (or the reverse)
  - duplicate feature ids
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PATH = REPO / "feature_list.json"


def main() -> int:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"check-feature-state: cannot read {PATH.name}: {exc}", file=sys.stderr)
        return 1

    features = data.get("features") or []
    errors: list[str] = []

    active = [f for f in features if f.get("status") == "in_progress"]
    if len(active) > 1:
        errors.append(
            "WIP>1: " + ", ".join(str(f.get("id")) for f in active)
        )

    ids = [str(f.get("id")) for f in features]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        errors.append("duplicate feature ids: " + ", ".join(duplicates))

    for feature in features:
        fid = str(feature.get("id") or "?")
        status = feature.get("status")
        passes = feature.get("passes")
        evidence = feature.get("evidence") or []

        if passes is True and not evidence:
            errors.append(f"{fid}: passes=true but evidence is empty")
        if status == "passing" and passes is not True:
            errors.append(f"{fid}: status=passing but passes is not true")
        if passes is True and status != "passing":
            errors.append(f"{fid}: passes=true but status={status!r}")

        for index, item in enumerate(evidence):
            if not isinstance(item, dict):
                errors.append(f"{fid}: evidence[{index}] is not an object")
                continue
            if not item.get("at"):
                errors.append(f"{fid}: evidence[{index}] has no 'at' timestamp")
            # Historical entries use either commands/notes or command/result.
            commands = item.get("commands") or item.get("command")
            if isinstance(commands, str):
                commands = [commands]
            if not commands:
                errors.append(f"{fid}: evidence[{index}] has no commands")
            if not (item.get("notes") or item.get("result")):
                errors.append(f"{fid}: evidence[{index}] has no notes/result")

    if not data.get("last_updated"):
        errors.append("last_updated is missing")
    for rule in ("single_active_feature", "passing_requires_evidence", "do_not_skip_verification"):
        if rule not in (data.get("rules") or {}):
            errors.append(f"rules.{rule} is missing")

    print(f"check-feature-state: {len(features)} features, {len(active)} in_progress")
    if errors:
        print("VIOLATIONS:")
        for error in errors:
            print(" -", error)
        return 1
    print("check-feature-state: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())