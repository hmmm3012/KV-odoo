#!/usr/bin/env bash
# Tier 1 HTTP harness smoke: login session + GET /web/webclient/load_menus (JSON).
# Source from staging-verify.sh / e2e-smoke.sh — do not run directly.
# Secrets: STAGING_HARNESS_LOGIN=user:password; optional STAGING_BASIC_AUTH_* for reverse proxy.

http_harness_curl_auth_args() {
  local -a args=()
  if [[ -n "${STAGING_BASIC_AUTH_USER:-}" && -n "${STAGING_BASIC_AUTH_PASSWORD:-}" ]]; then
    args+=(-u "${STAGING_BASIC_AUTH_USER}:${STAGING_BASIC_AUTH_PASSWORD}")
  fi
  if [[ ${#args[@]} -gt 0 ]]; then
    printf '%s\0' "${args[@]}"
  fi
}

http_harness_extract_csrf_token() {
  local body_file="$1"
  python3 - "$body_file" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
patterns = (
    r'<input[^>]*\bname=["\']csrf_token["\'][^>]*\bvalue=["\']([^"\']+)["\']',
    r'<input[^>]*\bvalue=["\']([^"\']+)["\'][^>]*\bname=["\']csrf_token["\']',
)
for pattern in patterns:
    match = re.search(pattern, text, re.I)
    if match:
        print(match.group(1))
        raise SystemExit(0)
raise SystemExit(1)
PY
}

http_harness_body_is_json() {
  local body_file="$1"
  python3 - "$body_file" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8", errors="replace").strip()
if not text:
    sys.exit(1)
lower = text.lower()
if lower.startswith("<!doctype") or lower.startswith("<html"):
    sys.exit(2)
try:
    json.loads(text)
except json.JSONDecodeError:
    sys.exit(3)
PY
}

# Returns 0 on pass; 1 fail; 2 skip (login unset).
# Sets HARNESS_HTTP_MSG for logging.
http_harness_smoke() {
  local base_url="${1%/}"
  HARNESS_HTTP_MSG=""

  if [[ -z "${STAGING_HARNESS_LOGIN:-}" ]]; then
    HARNESS_HTTP_MSG="SKIP (STAGING_HARNESS_LOGIN unset)"
    return 2
  fi

  local harness_user="${STAGING_HARNESS_LOGIN%%:*}"
  local harness_pass="${STAGING_HARNESS_LOGIN#*:}"
  if [[ "$harness_user" == "$STAGING_HARNESS_LOGIN" || -z "$harness_pass" ]]; then
    HARNESS_HTTP_MSG="FAIL  STAGING_HARNESS_LOGIN must be user:password"
    return 1
  fi

  local -a curl_auth=()
  if readarray -d '' curl_auth < <(http_harness_curl_auth_args); then
    :
  fi

  local cookie_jar body_login body_login_page body_menus
  cookie_jar="$(mktemp /tmp/harness-http-cookie-XXXX)"
  body_login="$(mktemp /tmp/harness-http-login-XXXX)"
  body_login_page="$(mktemp /tmp/harness-http-login-page-XXXX)"
  body_menus="$(mktemp /tmp/harness-http-menus-XXXX)"

  local get_code
  get_code=$(curl -sS "${curl_auth[@]}" -c "$cookie_jar" -b "$cookie_jar" -o "$body_login_page" \
    -w "%{http_code}" --max-time 20 \
    "$base_url/web/login" || echo "000")

  if [[ "$get_code" != "200" ]]; then
    HARNESS_HTTP_MSG="FAIL  GET /web/login -> $get_code (expected 200)"
    rm -f "$cookie_jar" "$body_login" "$body_login_page" "$body_menus"
    return 1
  fi

  local csrf_token=""
  if ! csrf_token="$(http_harness_extract_csrf_token "$body_login_page" 2>/dev/null)"; then
    HARNESS_HTTP_MSG="FAIL  GET /web/login: could not extract csrf_token"
    rm -f "$cookie_jar" "$body_login" "$body_login_page" "$body_menus"
    return 1
  fi
  rm -f "$body_login_page"

  local login_code
  login_code=$(curl -sS "${curl_auth[@]}" -c "$cookie_jar" -b "$cookie_jar" -o "$body_login" \
    -w "%{http_code}" --max-time 20 \
    -X POST "$base_url/web/login" \
    --data-urlencode "login=$harness_user" \
    --data-urlencode "password=$harness_pass" \
    --data-urlencode "csrf_token=$csrf_token" \
    --data-urlencode "redirect=" || echo "000")

  if [[ "$login_code" != "200" && "$login_code" != "303" ]]; then
    HARNESS_HTTP_MSG="FAIL  POST /web/login -> $login_code"
    rm -f "$cookie_jar" "$body_login" "$body_menus"
    return 1
  fi

  local menus_code
  menus_code=$(curl -sS "${curl_auth[@]}" -c "$cookie_jar" -b "$cookie_jar" -o "$body_menus" \
    -w "%{http_code}" --max-time 20 \
    "$base_url/web/webclient/load_menus/$(date +%s)" || echo "000")

  rm -f "$cookie_jar" "$body_login"

  if [[ "$menus_code" != "200" ]]; then
    HARNESS_HTTP_MSG="FAIL  GET /web/webclient/load_menus -> $menus_code (expected 200)"
    rm -f "$body_menus"
    return 1
  fi

  local json_rc=0
  http_harness_body_is_json "$body_menus" || json_rc=$?
  rm -f "$body_menus"

  case "$json_rc" in
    0)
      HARNESS_HTTP_MSG="PASS  GET /web/webclient/load_menus -> 200 (JSON)"
      return 0
      ;;
    2)
      HARNESS_HTTP_MSG="FAIL  load_menus body is HTML (white screen / server error page?)"
      return 1
      ;;
    *)
      HARNESS_HTTP_MSG="FAIL  load_menus body is not valid JSON"
      return 1
      ;;
  esac
}