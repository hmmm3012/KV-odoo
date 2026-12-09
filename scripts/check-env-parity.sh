#!/usr/bin/env bash
# Read-only parity check: installed module versions in staging vs production.
# Never writes to either database.
set -euo pipefail

STAGE_CONTAINER="${STAGE_DB_CONTAINER:-kv-odoo-19-test-db-1}"
PROD_CONTAINER="${PROD_DB_CONTAINER:-kv-odoo-db-1}"
STAGE_DB="${STAGE_DB:-odoo_19_test}"
PROD_DB="${PROD_DB:-odoo_19}"
STRICT=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --strict) STRICT=1; shift ;;
    -h|--help)
      echo "Usage: scripts/check-env-parity.sh [--strict]"
      echo "  Compares ir_module_module (state + version) between $STAGE_DB and $PROD_DB."
      exit 0
      ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

for c in "$STAGE_CONTAINER" "$PROD_CONTAINER"; do
  if ! docker ps --format '{{.Names}}' | grep -qx "$c"; then
    echo "check-env-parity: container '$c' is not running" >&2
    exit 1
  fi
done

query() {
  local container="$1" db="$2"
  docker exec "$container" bash -c \
    "psql -U \"\$POSTGRES_USER\" -d $(printf '%q' "$db") -tA -F '|' \
     -c \"SELECT name, state, COALESCE(latest_version, '') FROM ir_module_module WHERE state IN ('installed','to upgrade','to remove') ORDER BY name;\""
}

stage="$(mktemp)"
prod="$(mktemp)"
trap 'rm -f "$stage" "$prod"' EXIT
query "$STAGE_CONTAINER" "$STAGE_DB" > "$stage"
query "$PROD_CONTAINER" "$PROD_DB" > "$prod"

declare -A s p
while IFS='|' read -r n st v; do [[ -n "$n" ]] && s["$n"]="$st/$v"; done < "$stage"
while IFS='|' read -r n st v; do [[ -n "$n" ]] && p["$n"]="$st/$v"; done < "$prod"

all_names=$(printf '%s\n' "${!s[@]}" "${!p[@]}" | sort -u)
diff_count=0
echo "module | staging ($STAGE_DB) | production ($PROD_DB)"
for name in $all_names; do
  sv="${s[$name]:-MISSING}"
  pv="${p[$name]:-MISSING}"
  if [[ "$sv" != "$pv" ]]; then
    printf 'DIFF  %-40s %-24s %-24s\n' "$name" "$sv" "$pv"
    diff_count=$((diff_count + 1))
  fi
done

echo "check-env-parity: staging=${#s[@]} prod=${#p[@]} differences=$diff_count"
if [[ "$diff_count" -eq 0 ]]; then
  exit 0
fi
if [[ "$STRICT" -eq 1 ]]; then
  exit 1
fi
exit 0