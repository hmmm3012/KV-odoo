#!/usr/bin/env bash
# End-to-end smoke for the Odoo 19 test stack.
# Tier 1 HTTP session smoke when STAGING_HARNESS_LOGIN is set (or pass --http-smoke).
# Tier 2 Playwright is optional via scripts/staging-web-smoke.sh (STAGING_HARNESS_WEB=1).
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib/http-harness-smoke.sh
source "$REPO/scripts/lib/http-harness-smoke.sh"

BASE="${E2E_BASE_URL:-${STAGING_BASE_URL:-http://127.0.0.1:8269}}"
HTTP_SMOKE=0
fail=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --http-smoke) HTTP_SMOKE=1; shift ;;
    -h|--help)
      echo "Usage: scripts/e2e-smoke.sh [--http-smoke]"
      echo "  --http-smoke  require Tier 1 login+load_menus (also runs when STAGING_HARNESS_LOGIN is set)"
      exit 0
      ;;
    *) echo "unknown: $1" >&2; exit 2 ;;
  esac
done

case "$BASE" in
  *8069*|*8169*|*hrmkienviet.ddns.net*)
    echo "REFUSE: E2E base URL looks like production/staging-18 ($BASE)" >&2
    exit 2
    ;;
esac

check() {
  local url="$1" expect="${2:-200}"
  local code
  local -a curl_auth=()
  if readarray -d '' curl_auth < <(http_harness_curl_auth_args); then
    :
  fi
  code=$(curl -sS "${curl_auth[@]}" -o /tmp/e2e-body -w "%{http_code}" --max-time 8 "$url" || echo "000")
  if [[ "$code" == "$expect" ]]; then
    echo "PASS  $url -> $code"
  else
    echo "FAIL  $url -> $code (expected $expect)"
    fail=1
  fi
}

echo "e2e-smoke against $BASE"
check "$BASE/web/login" 200
check "$BASE/attendance" 200

if grep -q -i "odoo\|login\|chấm công\|attendance" /tmp/e2e-body; then
  echo "PASS  /attendance body looks like the portal"
else
  echo "FAIL  /attendance body did not contain an expected marker"
  fail=1
fi

# JS widget source is in the repo (bundled into web.assets_backend at runtime).
if [[ -f "$REPO/custom/hr_employee_kv/static/src/id_card_autofill.js" ]]; then
  echo "PASS  id_card_autofill.js present in the repo"
else
  echo "FAIL  missing id_card_autofill.js"
  fail=1
fi

run_tier1=0
if [[ -n "${STAGING_HARNESS_LOGIN:-}" ]]; then
  run_tier1=1
fi
if [[ "$HTTP_SMOKE" -eq 1 ]]; then
  run_tier1=1
fi

if [[ "$run_tier1" -eq 1 ]]; then
  echo
  echo "==> Tier 1 HTTP harness (login + load_menus JSON)"
  set +e
  http_harness_smoke "$BASE"
  http_rc=$?
  set -e
  echo "$HARNESS_HTTP_MSG"
  if [[ "$http_rc" -eq 1 ]]; then
    fail=1
  elif [[ "$http_rc" -eq 2 && "$HTTP_SMOKE" -eq 1 ]]; then
    echo "FAIL  --http-smoke requires STAGING_HARNESS_LOGIN"
    fail=1
  fi
else
  echo "SKIP  STAGING_HARNESS_LOGIN unset (no Tier 1 HTTP login smoke)"
fi

echo
echo "Role/menu/get_views checks live in unit tests:"
echo "  ./scripts/agent-verify.sh hr_employee_kv   # test_menus_and_i18n.py"
echo "  ./scripts/agent-verify.sh kv_hr_contract   # PDF /contracts/pdf/<id>"
echo "This script does not write to odoo_19_test unless Tier 1 login is used (read-only GET)."

if [[ "$fail" -ne 0 ]]; then
  echo "e2e-smoke: FAIL"
  exit 1
fi
echo "e2e-smoke: PASS"
exit 0