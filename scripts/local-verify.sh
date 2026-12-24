#!/usr/bin/env bash
# Runs the Odoo tests of one custom module on this computer, against this checkout.
# Needs only Docker. Uses no server, no shared database and no published port.
#
#   scripts/local-verify.sh <module> [--tags TAGS] [--alone] [--custom-root PATH] [--rebuild]
#
#   --tags TAGS         Odoo test tags (default /<module>), e.g. /hr_attendance_bridge:TestWhoami
#   --alone             install only this module and its dependencies. The default installs
#                       all our modules, as in production; some tests need that
#   --custom-root PATH  another checkout's custom/ directory (default: this one)
#   --rebuild           build the image and the template database again
#
# One container holds PostgreSQL and Odoo. It is removed after success, failure and
# a kill. Only an image and one Docker volume with template databases are kept:
#   docker volume rm kv-odoo-local-verify; docker images -q kv-odoo-local-verify | xargs docker rmi
#
# This does not replace agent-verify.sh before a deploy: the database here is blank,
# not a copy of the test database, and the Odoo build is the official odoo:19 image.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
SELF="$REPO/scripts/local-verify.sh"
NAME=kv-odoo-local-verify
BASE="${LOCAL_VERIFY_BASE_IMAGE:-odoo:19}"

usage() { sed -n '2,12p' "$SELF" | sed 's/^# \{0,1\}//'; }

module="" tags="" custom_root="$REPO/custom" rebuild=0 alone=0
args=("$@")
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tags) tags="${2:?--tags needs a value}"; shift 2 ;;
    --custom-root) custom_root="${2:?--custom-root needs a path}"; shift 2 ;;
    --rebuild) rebuild=1; shift ;;
    --alone) alone=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) [[ -z "$module" ]] || { echo "one module at a time" >&2; exit 2; }; module="$1"; shift ;;
  esac
done
[[ -n "$module" ]] || { usage >&2; exit 2; }
custom_root="$(cd "$custom_root" && pwd)"
helper() { python3 "$REPO/scripts/lib/odoo_tests.py" "$@"; }
install="$module"
[[ -f "$custom_root/$module/__manifest__.py" ]] || { echo "no module $module in $custom_root" >&2; exit 2; }
[[ "$alone" -eq 1 ]] || install="$(helper all "$custom_root")"
core_deps="$(helper core-deps "$custom_root" "$install")"
docker info >/dev/null 2>&1 || { echo "local-verify: Docker is not running" >&2; exit 2; }

# Wait for a machine-wide verify slot, shared with the other repos.
if [[ -z "${KBS_VERIFY_SLOT_HELD:-}" ]]; then
  exec perl "$REPO/scripts/verify-slot.pl" "$SELF" "${args[@]}"
fi

commit="$(git -C "$custom_root" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)"
[[ -z "$(git -C "$custom_root" status --porcelain -- . 2>/dev/null)" ]] || commit="$commit + uncommitted changes"
echo "local-verify: $module at $commit"

docker image inspect "$BASE" >/dev/null 2>&1 || docker pull "$BASE"
base_id="$(docker image inspect -f '{{.Id}}' "$BASE")"
hash() { shasum -a 256 | cut -c1-12; }
container="$NAME-$$"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/kv-local-verify.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/image"
cp "$REPO/scripts/local-verify/Dockerfile" "$tmp/image/"
# awk 1 ends every file with a newline, so that two lines never join.
awk 1 "$custom_root"/*/requirements.txt | sort -u >"$tmp/image/requirements.txt"
image="$NAME:$( { echo "$base_id"; cat "$tmp/image/"*; } | hash)"
if [[ "$rebuild" -eq 1 ]] || ! docker image inspect "$image" >/dev/null 2>&1; then
  echo "local-verify: building the test image $image"
  docker build -q --build-arg "BASE=$BASE" -t "$image" "$tmp/image" >/dev/null
fi
key="$( { echo "$image $core_deps"; cat "$REPO/scripts/local-verify/run.sh"; } | hash)"
[[ "$rebuild" -eq 0 ]] || docker run --rm -v "$NAME:/cache" "$image" rm -f "/cache/$key.tar"

log="$tmp/odoo.log"
cleanup() {
  rc=$?
  trap - EXIT
  exec 9>&- || true
  docker rm -f "$container" >/dev/null 2>&1 || true
  if [[ "$rc" -eq 0 ]]; then rm -rf "$tmp"; else rm -rf "$tmp/stdin" "$tmp/image"; echo "local-verify: log: $log"; fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

# Contract PDFs use the fonts in utils/, next to custom/ as in a release.
utils=()
if [[ -d "$custom_root/../utils" ]]; then
  utils=(-v "$(cd "$custom_root/../utils" && pwd):/mnt/utils:ro")
else
  echo "local-verify: no utils/ next to custom/: PDF tests will fail (git sparse-checkout add utils)"
fi

# The container stops itself when its stdin closes, and only this script holds the
# other end (fd 9). That also covers kill -9, when the trap above cannot run.
mkfifo "$tmp/stdin"
docker run -i --rm --init --name "$container" \
  --network none --memory 3g --shm-size 256m \
  -v "$NAME:/cache" -v "$custom_root:/mnt/custom:ro" ${utils[@]+"${utils[@]}"} \
  -v "$REPO/scripts/local-verify/run.sh:/run.sh:ro" \
  -e PYTHONDONTWRITEBYTECODE=1 -e INSTALL="$install" -e CORE_DEPS="$core_deps" \
  -e CACHE_KEY="$key" -e TEST_TAGS="${tags:-/$module}" \
  -e TIME_LIMIT="${LOCAL_VERIFY_TIME_LIMIT:-1200}" \
  "$image" bash /run.sh <"$tmp/stdin" >"$log" 2>&1 &
run_pid=$!
exec 9>"$tmp/stdin"

started=$SECONDS
rc=0
wait "$run_pid" || rc=$?
grep -E '^local-verify: |odoo\.addons\.\S*: (FAIL|ERROR): |^Traceback| (ERROR|CRITICAL) ' "$log" | head -60 || true
if summary="$(helper result "$log")" && [[ "$rc" -eq 0 ]]; then
  skipped="$(grep -cE 'odoo\.addons\..* (skipped|SKIP)' "$log" || true)"
  echo "local-verify: PASS $module at $commit: $summary (${skipped} skipped, $((SECONDS - started)) s)"
else
  [[ "$rc" -ne 124 ]] || echo "local-verify: stopped after the time limit (LOCAL_VERIFY_TIME_LIMIT)"
  tail -n 15 "$log"
  echo "local-verify: FAIL $module at $commit: $summary (exit code $rc)"
  exit 1
fi
