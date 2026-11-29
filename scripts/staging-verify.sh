#!/usr/bin/env bash
# Read-only smoke against the live Odoo 19 test stack (default DB odoo_19_test).
# Does not -u, DROP databases, or touch production.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
COMPOSE_PROJECT="kv-odoo-19-test"
DB="${STAGING_VERIFY_DB:-odoo_19_test}"
MUTATING=0
BASE_URL="${STAGING_BASE_URL:-http://127.0.0.1:8269}"
fail=0

usage() {
  cat <<'EOF'
Usage: scripts/staging-verify.sh [options]

  -d, --db NAME     database (default: odoo_19_test)
  --mutating        allowed only for odoo_19_staging_verify* clone DBs (B4)

Read-only checks:
  - odoo shell: admin + site captain load_menus / _visible_menu_ids
  - curl GET /web/login -> 200
  - when STAGING_HARNESS_LOGIN=user:password is set: POST login, GET load_menus -> 200

Never runs module upgrades against odoo_19_test. Self-hosted stack kv-odoo-19-test required.
EOF
}

refuse_db() {
  local name="$1"
  case "$name" in
    odoo|postgres|template0|template1|"")
      echo "REFUSE: protected database '$name'" >&2
      exit 2
      ;;
  esac
  if [[ "$name" == *".."* ]]; then
    echo "REFUSE: invalid database name '$name'" >&2
    exit 2
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -d|--db) DB="$2"; shift 2 ;;
    --mutating) MUTATING=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

refuse_db "$DB"

if [[ "$MUTATING" -eq 1 && "$DB" != odoo_19_staging_verify* ]]; then
  echo "REFUSE: --mutating only for odoo_19_staging_verify* clone DBs" >&2
  exit 2
fi

hdr() { printf '\n==> %s\n' "$*"; }

hdr "Menu smoke in odoo shell (read-only, db=$DB)"
set +e
docker compose --project-directory "$UPGRADE_DIR" -p "$COMPOSE_PROJECT" \
  exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf \
    -d "$DB" shell --no-http <<'PY'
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

hdr "HTTP /web/login"
code=$(curl -sS -o /tmp/staging-verify-body -w "%{http_code}" --max-time 15 "$BASE_URL/web/login" || echo "000")
if [[ "$code" == "200" ]]; then
  echo "PASS  $BASE_URL/web/login -> $code"
else
  echo "FAIL  $BASE_URL/web/login -> $code (expected 200)"
  fail=1
fi

if [[ -n "${STAGING_HARNESS_LOGIN:-}" ]]; then
  hdr "Authenticated load_menus (STAGING_HARNESS_LOGIN)"
  harness_user="${STAGING_HARNESS_LOGIN%%:*}"
  harness_pass="${STAGING_HARNESS_LOGIN#*:}"
  if [[ "$harness_user" == "$STAGING_HARNESS_LOGIN" || -z "$harness_pass" ]]; then
    echo "FAIL  STAGING_HARNESS_LOGIN must be user:password" >&2
    fail=1
  else
    cookie_jar="$(mktemp /tmp/staging-verify-cookie-XXXX)"
    login_code=$(curl -sS -c "$cookie_jar" -b "$cookie_jar" -o /tmp/staging-verify-login-body \
      -w "%{http_code}" --max-time 20 \
      -X POST "$BASE_URL/web/login" \
      --data-urlencode "login=$harness_user" \
      --data-urlencode "password=$harness_pass" \
      --data-urlencode "redirect=" || echo "000")
    if [[ "$login_code" != "200" && "$login_code" != "303" ]]; then
      echo "FAIL  POST /web/login -> $login_code"
      fail=1
    else
      menus_code=$(curl -sS -c "$cookie_jar" -b "$cookie_jar" -o /tmp/staging-verify-menus-body \
        -w "%{http_code}" --max-time 20 \
        "$BASE_URL/web/webclient/load_menus/$(date +%s)" || echo "000")
      if [[ "$menus_code" == "200" ]]; then
        echo "PASS  GET /web/webclient/load_menus -> $menus_code"
      else
        echo "FAIL  GET /web/webclient/load_menus -> $menus_code (expected 200)"
        fail=1
      fi
    fi
    rm -f "$cookie_jar"
  fi
else
  echo "SKIP  STAGING_HARNESS_LOGIN unset (no authenticated load_menus HTTP check)"
fi

echo
if [[ "$fail" -ne 0 ]]; then
  echo "staging-verify: FAIL"
  exit 1
fi
echo "staging-verify: PASS"
exit 0