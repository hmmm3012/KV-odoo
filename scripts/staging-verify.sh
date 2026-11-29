#!/usr/bin/env bash
# Read-only smoke against the live Odoo 19 test stack (default DB odoo_19_test).
# Does not -u, DROP databases, or touch production.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib/http-harness-smoke.sh
source "$REPO/scripts/lib/http-harness-smoke.sh"

UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
COMPOSE_PROJECT="kv-odoo-19-test"
DB="${STAGING_VERIFY_DB:-odoo_19_test}"
MUTATING=0
HTTP_SMOKE_ONLY=0
RUN_WEB=0
BASE_URL="${STAGING_BASE_URL:-http://127.0.0.1:8269}"
fail=0

usage() {
  cat <<'EOF'
Usage: scripts/staging-verify.sh [options]

  -d, --db NAME     database (default: odoo_19_test; only test DB names allowed)
  --mutating        allowed only for odoo_19_staging_verify* clone DBs (B4)
  --http-smoke      with --http-smoke-only: only Tier 1 HTTP (login + load_menus JSON)
  --http-smoke-only skip odoo shell; only Tier 1 HTTP checks (+ /web/login when not http-only)
  --web             run Tier 2 Playwright smoke (needs STAGING_HARNESS_WEB=1 or this flag)

Environment (never commit values):
  STAGING_HARNESS_LOGIN=user:password   Tier 1 authenticated load_menus (auto when set)
  STAGING_BASIC_AUTH_USER / STAGING_BASIC_AUTH_PASSWORD  optional reverse proxy on https://odoo.psm.im
  STAGING_HARNESS_WEB=1                 enable Tier 2 with --web
  STAGING_BASE_URL                      default http://127.0.0.1:8269

Read-only checks:
  - odoo shell: admin + site captain load_menus / _visible_menu_ids
  - curl GET /web/login -> 200
  - Tier 1: POST login, GET load_menus -> 200 + JSON body

Never runs module upgrades against odoo_19_test. Self-hosted stack kv-odoo-19-test required.
EOF
}

refuse_db() {
  local name="$1"
  case "$name" in
    odoo|postgres|template0|template1|odoo_staging|odoo_prod|production|"")
      echo "REFUSE: protected database '$name'" >&2
      exit 2
      ;;
  esac
  if [[ "$name" == *".."* ]]; then
    echo "REFUSE: invalid database name '$name'" >&2
    exit 2
  fi
  if [[ "$name" != "odoo_19_test" && "$name" != odoo_19_staging_verify* ]]; then
    echo "REFUSE: staging harness only allows odoo_19_test or odoo_19_staging_verify* (got '$name')" >&2
    exit 2
  fi
}

refuse_prod_url() {
  case "$BASE_URL" in
    *8069*|*8169*|*hrmkienviet.ddns.net*)
      echo "REFUSE: BASE_URL looks like production/staging-18 ($BASE_URL)" >&2
      exit 2
      ;;
  esac
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -d|--db) DB="$2"; shift 2 ;;
    --mutating) MUTATING=1; shift ;;
    --http-smoke-only) HTTP_SMOKE_ONLY=1; shift ;;
    --http-smoke) shift ;; # accepted for CLI symmetry with e2e-smoke; Tier 1 runs when login env set
    --web) RUN_WEB=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ "${STAGING_HARNESS_WEB:-}" == "1" ]]; then
  RUN_WEB=1
fi

refuse_db "$DB"
refuse_prod_url

if [[ "$MUTATING" -eq 1 && "$DB" != odoo_19_staging_verify* ]]; then
  echo "REFUSE: --mutating only for odoo_19_staging_verify* clone DBs" >&2
  exit 2
fi

hdr() { printf '\n==> %s\n' "$*"; }

if [[ "$HTTP_SMOKE_ONLY" -eq 0 ]]; then
  hdr "Menu smoke in odoo shell (read-only, db=$DB)"
  set +e
  docker compose --project-directory "$UPGRADE_DIR" -p "$COMPOSE_PROJECT" \
    exec -T odoo python3 /opt/odoo/odoo-bin shell -c /etc/odoo/odoo.conf \
      -d "$DB" --no-http <<'PY'
def check_user(user):
    menu = env["ir.ui.menu"].with_user(user)
    visible = menu._visible_menu_ids(debug=False)
    if not isinstance(visible, frozenset) or not visible:
        raise SystemExit(f"{user.login}: _visible_menu_ids empty or wrong type")
    menu.load_menus(debug=False)

check_user(env.ref("base.user_admin"))

captain_group = env.ref(
    "hr_attendance_portal.group_hr_attendance_site_captain",
    raise_if_not_found=False,
)
captain = env["res.users"]
if captain_group:
    captain = env["res.users"].sudo().search(
        [("group_ids", "in", captain_group.ids)],
        limit=1,
    )
if captain:
    check_user(captain)
else:
    print("skip: no site captain user on database (menu paths checked for admin only)")
PY
  shell_rc=$?
  set -e
  if [[ "$shell_rc" -ne 0 ]]; then
    echo "FAIL  odoo shell menu smoke (exit $shell_rc)"
    fail=1
  else
    echo "PASS  odoo shell menu smoke"
  fi
else
  echo "SKIP  odoo shell (--http-smoke-only)"
fi

hdr "HTTP /web/login"
curl_auth=()
if readarray -d '' curl_auth < <(http_harness_curl_auth_args); then
  :
fi
code=$(curl -sS "${curl_auth[@]}" -o /tmp/staging-verify-body -w "%{http_code}" --max-time 15 "$BASE_URL/web/login" || echo "000")
if [[ "$code" == "200" ]]; then
  echo "PASS  $BASE_URL/web/login -> $code"
else
  echo "FAIL  $BASE_URL/web/login -> $code (expected 200)"
  fail=1
fi

hdr "Tier 1 HTTP harness (login + load_menus JSON)"
set +e
http_harness_smoke "$BASE_URL"
http_rc=$?
set -e
echo "$HARNESS_HTTP_MSG"
if [[ "$http_rc" -eq 1 ]]; then
  fail=1
fi

if [[ "$RUN_WEB" -eq 1 ]]; then
  hdr "Tier 2 Playwright web smoke"
  export STAGING_VERIFY_DB="$DB"
  set +e
  HARNESS_WEB_FORCE=1 "$REPO/scripts/staging-web-smoke.sh"
  web_rc=$?
  set -e
  if [[ "$web_rc" -ne 0 ]]; then
    fail=1
  fi
fi

echo
if [[ "$fail" -ne 0 ]]; then
  echo "staging-verify: FAIL"
  exit 1
fi
echo "staging-verify: PASS"
exit 0