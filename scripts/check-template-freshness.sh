#!/usr/bin/env bash
# Read-only: fail if odoo_19_test_tpl is missing a custom module or lags odoo_19_test.
# Never writes to odoo_19_test, the template, production, or Odoo 18 staging.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
COMPOSE_PROJECT="kv-odoo-19-test"
TEMPLATE_DB="${TEMPLATE_DB:-odoo_19_test_tpl}"
SOURCE_DB="${SOURCE_DB:-odoo_19_test}"
WARN_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --warn) WARN_ONLY=1; shift ;;
    -h|--help)
      echo "Usage: scripts/check-template-freshness.sh [--warn]"
      exit 0
      ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

modules=()
for d in "$REPO"/custom/*/; do
  [[ -f "$d/__manifest__.py" ]] || continue
  modules+=("$(basename "$d")")
done
if [[ "${#modules[@]}" -eq 0 ]]; then
  echo "check-template-freshness: no custom modules found" >&2
  exit 2
fi

in_list=""
for m in "${modules[@]}"; do
  in_list+="'$m',"
done
in_list="${in_list%,}"

query() {
  local db="$1"
  docker compose --project-directory "$UPGRADE_DIR" -p "$COMPOSE_PROJECT" \
    exec -T db bash -c "psql -U \"\$POSTGRES_USER\" -d $(printf '%q' "$db") -tA -F '|'" <<SQL
SELECT name, COALESCE(latest_version, '') FROM ir_module_module
WHERE name IN ($in_list) ORDER BY name;
SQL
}

# A pg_dump taken mid-upgrade can restore a schema without core indexes; the
# module versions still match, but Odoo fails on ir_model_data's ON CONFLICT.
schema_count() {
  local db="$1"
  docker compose --project-directory "$UPGRADE_DIR" -p "$COMPOSE_PROJECT" \
    exec -T db bash -c "psql -U \"\$POSTGRES_USER\" -d $(printf '%q' "$db") -tA" <<SQL
SELECT count(*) FROM pg_indexes
WHERE schemaname = 'public'
  AND indexname IN (
    'ir_model_data_pkey',
    'ir_model_data_module_name_uniq_index',
    'ir_module_module_pkey'
  );
SQL
}

tmp_tpl="$(mktemp)"
tmp_src="$(mktemp)"
trap 'rm -f "$tmp_tpl" "$tmp_src"' EXIT

if ! query "$TEMPLATE_DB" > "$tmp_tpl" 2>/dev/null; then
  echo "check-template-freshness: cannot query template '$TEMPLATE_DB' (run scripts/agent-reset-testdb.sh --refresh-template)" >&2
  exit 1
fi
if ! query "$SOURCE_DB" > "$tmp_src"; then
  echo "check-template-freshness: cannot query source '$SOURCE_DB'" >&2
  exit 1
fi

tpl_schema="$(schema_count "$TEMPLATE_DB" 2>/dev/null | tr -d '[:space:]')" || tpl_schema=""
if [[ "$tpl_schema" != "3" ]]; then
  echo "check-template-freshness: FAIL template '$TEMPLATE_DB' is missing core constraints (${tpl_schema:-0}/3); run scripts/agent-reset-testdb.sh --refresh-template" >&2
  exit 1
fi

declare -A tpl src
while IFS='|' read -r name ver; do
  [[ -n "$name" ]] && tpl["$name"]="$ver"
done < "$tmp_tpl"
while IFS='|' read -r name ver; do
  [[ -n "$name" ]] && src["$name"]="$ver"
done < "$tmp_src"

fail=0
for m in "${modules[@]}"; do
  tv="${tpl[$m]:-MISSING}"
  sv="${src[$m]:-MISSING}"
  if [[ "$tv" != "$sv" ]]; then
    printf 'DIFF  %-32s template=%-12s source=%-12s\n' "$m" "$tv" "$sv"
    fail=1
  fi
done

if [[ "$fail" -eq 0 ]]; then
  echo "check-template-freshness: OK (${#modules[@]} modules match $SOURCE_DB)"
  exit 0
fi
if [[ "$WARN_ONLY" -eq 1 ]]; then
  echo "check-template-freshness: WARN (template lags $SOURCE_DB; refresh before trusting runtime tests)"
  exit 0
fi
echo "check-template-freshness: FAIL (run scripts/agent-reset-testdb.sh --refresh-template)" >&2
exit 1