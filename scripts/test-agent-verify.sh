#!/usr/bin/env bash
# Self-test of agent-verify.sh with a stubbed docker: needs no server and no Docker.
# Proves which code is mounted and tested, and that a run without tests fails.
set -euo pipefail
cd "$(dirname "$0")/.."

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/checkout/custom" "$tmp/upgrade"
cat >"$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
# Stands in for "docker compose exec db" and "docker compose run odoo".
case "$*" in
  "ps "*) ;;
  *" run "*)
    printf '%s\0' "$@" >"$STUB_DIR/run-args"
    echo "2026-01-01 00:00:00,000 1 INFO ? odoo: addons paths: _NamespacePath(['/opt/odoo/addons', '${STUB_ADDONS:-/mnt/kv-checkout}'])"
    [[ -z "${STUB_TESTS:-}" ]] || echo "2026-01-01 00:00:00,000 1 INFO x odoo.tests.result: $STUB_TESTS when loading database 'x'"
    exit "${STUB_EXIT:-0}"
    ;;
  *" exec "*pg_indexes*) echo 3 ;;
  *" exec "*pg_database_size*) echo 200000000 ;;
  *" exec "*"SELECT 1 FROM pg_database"*) echo 1 ;;
  *" exec "*"ps -eo"*) exit 1 ;;  # no template restore is running
  *" exec "*) cat >>"$STUB_DIR/sql" ;;
esac
STUB
# xpath_check needs lxml and a full Odoo source; it is not what is tested here.
printf '#!/usr/bin/env bash\nif [[ "$*" == *lxml* ]]; then exit 0; fi\nif [[ "$*" == *xpath_check.py* ]]; then exit "${STUB_XPATH:-0}"; fi\nexec %q "$@"\n' \
  "$(command -v python3)" >"$tmp/bin/python3"
printf '#!/usr/bin/env bash\nexit 0\n' >"$tmp/bin/ruff"
chmod +x "$tmp/bin/"*

# A second checkout with two modules: it must be this one that gets tested.
for module in kv_dep kv_probe; do
  mkdir -p "$tmp/checkout/custom/$module/tests"
  : >"$tmp/checkout/custom/$module/__init__.py"
  echo 'from . import test_one' >"$tmp/checkout/custom/$module/tests/__init__.py"
  : >"$tmp/checkout/custom/$module/tests/test_one.py"
done
echo '{"name": "dep", "depends": ["hr"]}' >"$tmp/checkout/custom/kv_dep/__manifest__.py"
echo '{"name": "probe", "depends": ["web", "kv_dep"]}' >"$tmp/checkout/custom/kv_probe/__manifest__.py"
git -C "$tmp/checkout" init -q
git -C "$tmp/checkout" add .
git -C "$tmp/checkout" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false commit -qm probe
sha="$(git -C "$tmp/checkout" rev-parse HEAD)"

export STUB_DIR="$tmp" KV_ODOO19_UPGRADE_DIR="$tmp/upgrade"
fail() { echo "FAIL  $*"; touch "$tmp/failed"; }
# expect <name> <exit code> <text in the output> [VAR=value...]
expect() {
  local name="$1" want="$2" text="$3" rc=0 out
  shift 3
  out="$(mktemp "$tmp/out.XXXXXX")"
  env PATH="$tmp/bin:$PATH" HOME="$tmp" TMPDIR="$tmp" "$@" ./scripts/agent-verify.sh kv_probe \
    --custom-root "$tmp/checkout/custom" ${FLAGS:-} >"$out" 2>&1 || rc=$?
  if [[ "$rc" -eq "$want" ]] && grep -qF -- "$text" "$out"; then
    echo "ok    $name"
  else
    fail "$name (exit $rc, expected $want and: $text)"
    sed 's/^/      /' "$out"
  fi
}
check() {
  if "${@:2}"; then echo "ok    $1"; else fail "$1"; fi
}
has_args() { python3 - "$tmp/run-args" "$@" <<'PY'
import sys
args = open(sys.argv[1]).read().split("\0")[:-1]
want = sys.argv[2:]
sys.exit(not any(args[i:i + len(want)] == want for i in range(len(args))))
PY
}

passed="0 failed, 0 error(s) of 7 tests"
expect "a passing run names the commit" 0 "agent-verify: PASS kv_probe at $sha" STUB_TESTS="$passed"
root="$(cd "$tmp/checkout/custom" && pwd -P)"
check "the checkout is mounted read-only" has_args -v "$root:/mnt/kv-checkout:ro"
check "the module and its custom dependencies are upgraded" has_args -u kv_dep,kv_probe
check "only the module's tests run" has_args --test-tags=/kv_probe
check "the temporary database is dropped" grep -q '^DROP DATABASE IF EXISTS odoo_19_agent_' "$tmp/sql"

# Run the command that goes into the container, with a config like the server's.
run_inner() {
  printf '[options]\naddons_path = %s\n' "$1" >"$tmp/odoo.conf"
  python3 - "$tmp" <<'PY'
import subprocess, sys
tmp = sys.argv[1]
args = open(f"{tmp}/run-args").read().split("\0")[:-1]
at = args.index("bash")
script = args[at + 2].replace("/etc/odoo/odoo.conf", f"{tmp}/odoo.conf")
script = script.replace("exec python3 /opt/odoo/odoo-bin", "echo")
done = subprocess.run(["bash", "-c", script, *args[at + 3:]], text=True, capture_output=True)
print(done.returncode, done.stdout, done.stderr)
PY
}
inner="$(run_inner '/opt/odoo/addons, /opt/odoo-release/envs/staging/current/custom')"
check "the addons path has the checkout instead of the release" \
  grep -q -- '^0 .*--addons-path=/opt/odoo/addons,/mnt/kv-checkout -d ' <<<"$inner"
inner="$(run_inner '/opt/odoo/addons,/somewhere/else')"
check "an unknown custom directory stops the run" grep -q '^1 .*cannot tell' <<<"$(tr '\n' ' ' <<<"$inner")"

# Independent of each other, so three at a time.
expect "zero tests fail" 1 "nothing was tested" STUB_TESTS="0 failed, 0 error(s) of 0 tests" &
expect "no result line fails" 1 "no test result line" &
expect "a failed test fails" 1 "7 tests, 1 failed" STUB_TESTS="1 failed, 0 error(s) of 7 tests" &
wait
expect "a test error fails" 1 "7 tests, 0 failed, 2 errors" STUB_TESTS="0 failed, 2 error(s) of 7 tests" &
expect "an Odoo crash fails" 1 "agent-verify: FAIL" STUB_TESTS="$passed" STUB_EXIT=1 &
expect "running the release's code fails" 1 "did not load custom modules from the checkout" STUB_TESTS="$passed" STUB_ADDONS=/opt/odoo-release/envs/staging/current/custom &
wait
expect "a check that could not run is named" 0 "NOT CHECKED: xpath_check" STUB_TESTS="$passed" STUB_XPATH=3 &
FLAGS=--skip-runtime expect "a static run says the tests did not run" 0 "NOT CHECKED: Odoo tests" &
wait

echo 'from . import nothing' >"$tmp/checkout/custom/kv_probe/tests/__init__.py"
expect "a test file that is not imported fails" 1 "test_one.py is not imported" STUB_TESTS="$passed"
git -C "$tmp/checkout" checkout -q .
echo '# edited' >>"$tmp/checkout/custom/kv_probe/__init__.py"
expect "uncommitted changes are named" 0 "at $sha + uncommitted changes" STUB_TESTS="$passed"

[[ ! -e "$tmp/failed" ]] || { echo "test-agent-verify: FAILED"; exit 1; }
echo "test-agent-verify: OK"
