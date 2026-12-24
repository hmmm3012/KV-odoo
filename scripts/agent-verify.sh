#!/usr/bin/env bash
# Definition of done for one custom module (or --all).
# Runs static gates, then upgrades + unit tests on a disposable DB.
# The code tested is the checkout (--custom-root, default this repo's custom/),
# mounted over the release the test stack normally runs. The commit is printed.
# Never writes to odoo_19_test, production, or Odoo 18 staging.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
COMPOSE_PROJECT="kv-odoo-19-test"
export PATH="$HOME/.local/bin:$PATH"

RED=$'\033[31m'
GRN=$'\033[32m'
YLW=$'\033[33m'
BLD=$'\033[1m'
RST=$'\033[0m'

MODULE=""
ALL=0
KEEP_DB=0
SKIP_RUNTIME=0
CUSTOM_ROOT=""
declare -a GATE_NAMES=()
declare -a GATE_RESULTS=()
TMPDB=""
FILESTORE=""
LOG=""
# Exit code of a check that could not check anything.
NOT_CHECKED=3
CHECKOUT_MOUNT=/mnt/kv-checkout

usage() {
  cat <<'EOF'
Usage: scripts/agent-verify.sh <module> | --all
  --skip-runtime       only static gates (ruff, compile, XML, xpath, invariants)
  --keep-db            do not drop the temp database after a failed or successful run
  --custom-root PATH   custom addons directory to check and test (default: <repo>/custom)
EOF
}

ok()  { printf '%sPASS%s  %s\n' "$GRN" "$RST" "$*"; }
bad() { printf '%sFAIL%s  %s\n' "$RED" "$RST" "$*"; }
skip() { printf '%sNOT CHECKED%s  %s\n' "$YLW" "$RST" "$*"; }
hdr() { printf '\n%s==> %s%s\n' "$BLD" "$*" "$RST"; }

record() {
  GATE_NAMES+=("$1")
  GATE_RESULTS+=("$2")
}

cleanup() {
  local rc=$?
  if [[ -n "$TMPDB" && "$KEEP_DB" -eq 0 ]]; then
    "$REPO/scripts/agent-reset-testdb.sh" --drop "$TMPDB" >/dev/null 2>&1 || true
  fi
  if [[ -n "$FILESTORE" && -d "$FILESTORE" ]]; then
    rm -rf "$FILESTORE"
  fi
  exit "$rc"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --all) ALL=1; shift ;;
    --skip-runtime) SKIP_RUNTIME=1; shift ;;
    --keep-db) KEEP_DB=1; shift ;;
    --custom-root)
      CUSTOM_ROOT="$2"
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [[ -z "$MODULE" && "$1" != --* ]]; then
        MODULE="$1"; shift
      else
        echo "unknown argument: $1" >&2; usage; exit 2
      fi
      ;;
  esac
done

exec </dev/null

if [[ -z "$CUSTOM_ROOT" ]]; then
  CUSTOM_ROOT="$REPO/custom"
fi
if [[ ! -d "$CUSTOM_ROOT" ]]; then
  echo "Custom addons root not found: $CUSTOM_ROOT" >&2
  exit 2
fi

CUSTOM_ROOT="$(cd "$CUSTOM_ROOT" && pwd -P)"

COMMIT="$(git -C "$CUSTOM_ROOT" rev-parse HEAD 2>/dev/null || true)"
if [[ -z "$COMMIT" ]]; then
  COMMIT="unknown (not a git checkout)"
elif [[ -n "$(git -C "$CUSTOM_ROOT" status --porcelain -- . 2>/dev/null)" ]]; then
  COMMIT="$COMMIT + uncommitted changes"
fi

if [[ "$ALL" -eq 1 ]]; then
  rc=0
  modules=()
  for d in "$CUSTOM_ROOT"/*/; do
    [[ -f "$d/__manifest__.py" ]] || continue
    modules+=("$(basename "$d")")
  done
  if [[ "${#modules[@]}" -eq 0 ]]; then
    echo "No custom modules found under $CUSTOM_ROOT" >&2
    exit 2
  fi
  extra=()
  [[ "$SKIP_RUNTIME" -eq 1 ]] && extra+=(--skip-runtime)
  [[ "$KEEP_DB" -eq 1 ]] && extra+=(--keep-db)
  for m in "${modules[@]}"; do
    echo "========== $m =========="
    if ! "$0" "$m" --custom-root "$CUSTOM_ROOT" ${extra[@]+"${extra[@]}"}; then
      rc=1
    fi
  done
  exit "$rc"
fi

if [[ -z "$MODULE" ]]; then
  usage; exit 2
fi
if [[ ! -d "$CUSTOM_ROOT/$MODULE" ]]; then
  echo "Unknown custom module: $MODULE (expected $CUSTOM_ROOT/$MODULE)" >&2
  exit 2
fi

run_gate() {
  local name="$1" rc=0; shift
  hdr "$name"
  "$@" || rc=$?
  if [[ "$rc" -eq 0 ]]; then
    ok "$name"
    record "$name" "PASS"
    return 0
  elif [[ "$rc" -eq "$NOT_CHECKED" ]]; then
    skip "$name"
    record "$name" "SKIP"
    return 0
  else
    bad "$name"
    record "$name" "FAIL"
    return 1
  fi
}

STATIC_FAIL=0
echo "agent-verify: $MODULE from $CUSTOM_ROOT"
echo "agent-verify: commit $COMMIT"

# --- ruff ---
if command -v ruff >/dev/null 2>&1; then
  run_gate "ruff check $MODULE" ruff check --config "$REPO/pyproject.toml" "$CUSTOM_ROOT/$MODULE" || STATIC_FAIL=1
else
  skip "ruff is not on PATH (install the standalone binary to ~/.local/bin)"
  record "ruff check" "SKIP"
fi

# --- compile ---
run_gate "py_compile $MODULE" python3 -m compileall -q "$CUSTOM_ROOT/$MODULE" || STATIC_FAIL=1

# --- XML well-formed ---
xml_parse() {
  python3 - "$CUSTOM_ROOT/$MODULE" <<'PY'
import sys, pathlib, xml.etree.ElementTree as ET
root = pathlib.Path(sys.argv[1])
errors = 0
files = list(root.rglob("*.xml"))
for p in files:
    try:
        ET.parse(p)
    except Exception as exc:
        print(f"{p}: {exc}")
        errors += 1
print(f"parsed {len(files)} XML files, {errors} error(s)")
sys.exit(1 if errors else 0)
PY
}
run_gate "XML parse $MODULE" xml_parse || STATIC_FAIL=1

# --- every test file is loaded by Odoo ---
run_gate "test files are imported" python3 "$REPO/scripts/check-test-imports.py" --custom-root "$CUSTOM_ROOT" || STATIC_FAIL=1

# --- invariants ---
run_gate "Odoo 19 invariants" python3 "$REPO/scripts/check-odoo19-invariants.py" --repo "$REPO" || STATIC_FAIL=1

# --- xpath (lxml on host, else inside the already-running test container, read-only) ---
xpath_check() {
  local xpath_custom_mount=/tmp/kv-harness-custom
  # Limit to this module's views when possible: still need combined stack, but only report this module?
  # Check all custom views: a change in one module can break another inherit. Fast enough.
  if python3 -c 'from lxml import etree' >/dev/null 2>&1; then
    python3 "$REPO/scripts/xpath_check.py" --custom-root "$CUSTOM_ROOT" --all-custom
    return
  fi
  if ! docker ps --format '{{.Names}}' | grep -qx 'kv-odoo-19-test-odoo-1'; then
    echo "lxml is not on the host and kv-odoo-19-test-odoo-1 is not running; cannot run xpath_check." >&2
    return 1
  fi
  # Copy script+module list and checkout custom tree into the container without restarting it,
  # then run read-only (no database flag).
  docker exec kv-odoo-19-test-odoo-1 sh -c "rm -rf '$xpath_custom_mount' && mkdir -p /tmp/kv-harness-scripts '$xpath_custom_mount'"
  docker cp "$REPO/scripts/xpath_check.py" kv-odoo-19-test-odoo-1:/tmp/kv-harness-scripts/xpath_check.py
  docker cp "$REPO/scripts/installed-modules-19.txt" kv-odoo-19-test-odoo-1:/tmp/kv-harness-scripts/installed-modules-19.txt
  docker cp "$CUSTOM_ROOT/." kv-odoo-19-test-odoo-1:"$xpath_custom_mount/"
  docker exec kv-odoo-19-test-odoo-1 python3 /tmp/kv-harness-scripts/xpath_check.py \
    --addons-root /opt/odoo --custom-root "$xpath_custom_mount" --all-custom
}
run_gate "xpath_check (77-module stack)" xpath_check || STATIC_FAIL=1

if [[ "$SKIP_RUNTIME" -eq 1 ]]; then
  echo
  echo "Skipped runtime gates (--skip-runtime)."
else
  if [[ "$STATIC_FAIL" -ne 0 ]]; then
    echo "Static gates failed; skipping runtime to avoid starting a temp DB."
  else
    trap cleanup EXIT
    hdr "Temp DB from template (not odoo_19_test)"
    TMPDB="$("$REPO/scripts/agent-reset-testdb.sh" --create)"
    echo "    temp DB: $TMPDB"
    if [[ "$TMPDB" != odoo_19_agent_* ]]; then
      echo "REFUSE: unexpected temp DB name $TMPDB" >&2
      exit 2
    fi
    FILESTORE="$(mktemp -d /tmp/kv-odoo-agent-fs-XXXX)"
    LOG="$(mktemp "${TMPDIR:-/tmp}/kv-odoo-agent-log-XXXX")"
    # The template still has the schema of the release on the test stack, so upgrade
    # the custom modules this one depends on too. Only this module's tests run.
    UPDATE="$(python3 "$REPO/scripts/lib/odoo_tests.py" deps "$CUSTOM_ROOT" "$MODULE")"
    hdr "odoo-bin -u $UPDATE --test-tags=/$MODULE on $TMPDB"
    # Same addons path as the test stack, with the release's custom/ replaced by the
    # checkout. Taken from the config so that the core directories stay the same.
    # shellcheck disable=SC2016
    IN_CONTAINER='
      conf=/etc/odoo/odoo.conf
      addons="$(python3 - "$conf" "$1" <<"PY"
import configparser, sys
parser = configparser.RawConfigParser(strict=False)
parser.read(sys.argv[1])
paths = [p.strip() for p in parser.get("options", "addons_path", fallback="").split(",") if p.strip()]
core = [p for p in paths if not p.startswith(("/opt/odoo-release", "/opt/odoo-custom", "/opt/odoo/custom"))]
if not core or len(core) == len(paths):
    sys.exit("cannot tell the custom directory from the core ones in addons_path: %s" % paths)
print(",".join([*core, sys.argv[2]]))
PY
      )" || exit 1
      shift
      exec python3 /opt/odoo/odoo-bin -c "$conf" --addons-path="$addons" "$@"'
    set +e
    docker compose --project-directory "$UPGRADE_DIR" -p "$COMPOSE_PROJECT" \
      run --rm --no-deps --no-TTY --name "kv-odoo-19-agent-$$" \
      -v "$FILESTORE:/var/lib/odoo" \
      -v "$CUSTOM_ROOT:$CHECKOUT_MOUNT:ro" \
      -e PYTHONDONTWRITEBYTECODE=1 \
      -e ODOO_MAX_CRON_THREADS=0 \
      odoo bash -c "$IN_CONTAINER" agent-verify "$CHECKOUT_MOUNT" \
        -d "$TMPDB" --db-filter="^${TMPDB}$" \
        --http-interface=127.0.0.1 --http-port=8069 \
        --max-cron-threads=0 --workers=0 \
        --limit-time-real=0 --limit-time-cpu=0 \
        --stop-after-init \
        -u "$UPDATE" --test-enable --test-tags="/$MODULE" \
        --log-level=test 2>&1 | tee "$LOG"
    rc=${PIPESTATUS[0]}
    set -e

    # Observability signals
    echo
    echo "--- signals ---"
    tb=$(grep -c 'Traceback (most recent call last)' "$LOG" || true)
    err=$(grep -cE '^[0-9-].* ERROR ' "$LOG" || true)
    echo "    odoo exit: $rc"
    echo "    Traceback count: $tb"
    echo "    ERROR lines: $err"
    if grep -E 'odoo_19_test[^-_a-zA-Z0-9]|db_name = odoo_19_test' "$LOG" | grep -vq "$TMPDB"; then
      echo "    warning: log mentions odoo_19_test; confirm the run used $TMPDB"
    fi
    echo "    target DB (expected $TMPDB):"
    grep -E "database.*$TMPDB|'$TMPDB'|db:$TMPDB" "$LOG" | head -5 | sed 's/^/      /' || true

    tests_ok=1
    if [[ "$rc" -ne 0 ]]; then
      tests_ok=0
    fi
    # Zero tests is a failure: the module is not installed in the template, or its
    # test files are not imported.
    summary="$(python3 "$REPO/scripts/lib/odoo_tests.py" result "$LOG")" || tests_ok=0
    echo "    tests: $summary"
    # Odoo logs the addons it really uses. Require the checkout, and no release.
    addons_line="$(grep -m1 'addons paths:' "$LOG" || true)"
    if [[ "$addons_line" != *"$CHECKOUT_MOUNT"* || "$addons_line" == */opt/odoo-release* ]]; then
      echo "    REFUSE: Odoo did not load custom modules from the checkout: ${addons_line:-no addons path in the log}"
      tests_ok=0
    fi
    if [[ "$tests_ok" -eq 1 ]]; then
      ok "upgrade + unit tests $MODULE on $TMPDB"
      record "upgrade+tests $MODULE ($summary)" "PASS"
    else
      bad "upgrade + unit tests $MODULE on $TMPDB (see log $LOG)"
      record "upgrade+tests $MODULE ($summary)" "FAIL"
    fi
  fi
fi

echo
printf '%s==> Summary%s\n' "$BLD" "$RST"
fail=0
not_checked=()
for i in "${!GATE_NAMES[@]}"; do
  r="${GATE_RESULTS[$i]}"
  if [[ "$r" == "PASS" ]]; then
    printf '  %sPASS%s  %s\n' "$GRN" "$RST" "${GATE_NAMES[$i]}"
  elif [[ "$r" == "SKIP" ]]; then
    printf '  %sNOT CHECKED%s  %s\n' "$YLW" "$RST" "${GATE_NAMES[$i]}"
    not_checked+=("${GATE_NAMES[$i]}")
  else
    printf '  %sFAIL%s  %s\n' "$RED" "$RST" "${GATE_NAMES[$i]}"
    fail=1
  fi
done
if [[ "$STATIC_FAIL" -ne 0 ]]; then
  fail=1
fi
if [[ "$fail" -ne 0 ]]; then
  echo "agent-verify: FAIL $MODULE at $COMMIT"
  exit 1
fi
[[ "$SKIP_RUNTIME" -eq 0 ]] || not_checked+=("Odoo tests (--skip-runtime)")
result="agent-verify: PASS $MODULE at $COMMIT"
if [[ "${#not_checked[@]}" -gt 0 ]]; then
  result+=", NOT CHECKED: $(printf '%s; ' "${not_checked[@]}" | sed 's/; $//')"
fi
echo "$result"
exit 0
