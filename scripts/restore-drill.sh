#!/usr/bin/env bash
# Restore drill on the STAGING cluster only: dump odoo_19_test, restore into a
# throwaway database, compare installed-module counts, then drop it.
set -euo pipefail

UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
COMPOSE_PROJECT="kv-odoo-19-test"
DB_CONTAINER="${STAGE_DB_CONTAINER:-kv-odoo-19-test-db-1}"
SOURCE_DB="${SOURCE_DB:-odoo_19_test}"
KEEP=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep) KEEP=1; shift ;;
    -h|--help)
      echo "Usage: scripts/restore-drill.sh [--keep]"
      echo "  Restores a dump of $SOURCE_DB into odoo_19_restore_drill_* on the test cluster."
      exit 0
      ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

DRILL="odoo_19_restore_drill_$(date +%Y%m%d_%H%M%S)_$$"

cleanup() {
  if [[ "$KEEP" -eq 0 ]]; then
    docker exec "$DB_CONTAINER" bash -c \
      "dropdb -U \"\$POSTGRES_USER\" --if-exists $(printf '%q' "$DRILL")" >/dev/null 2>&1 || true
  else
    echo "kept drill database: $DRILL"
  fi
}
trap cleanup EXIT

if ! docker ps --format '{{.Names}}' | grep -qx "$DB_CONTAINER"; then
  echo "restore-drill: container '$DB_CONTAINER' is not running" >&2
  exit 1
fi

echo "==> creating $DRILL and restoring $SOURCE_DB"
docker exec -e DRILL="$DRILL" "$DB_CONTAINER" bash -c '
  set -euo pipefail
  createdb -U "$POSTGRES_USER" -O "$POSTGRES_USER" "$DRILL"
  pg_dump -U "$POSTGRES_USER" --no-owner --no-acl odoo_19_test \
    | psql -U "$POSTGRES_USER" -d "$DRILL" -v ON_ERROR_STOP=1 --quiet
'

count_installed() {
  local db="$1"
  docker exec "$DB_CONTAINER" bash -c \
    "psql -U \"\$POSTGRES_USER\" -d $(printf '%q' "$db") -tAc \"SELECT count(*) FROM ir_module_module WHERE state='installed';\""
}
count_tables() {
  local db="$1"
  docker exec "$DB_CONTAINER" bash -c \
    "psql -U \"\$POSTGRES_USER\" -d $(printf '%q' "$db") -tAc \"SELECT count(*) FROM pg_class WHERE relkind='r';\""
}

src_mods=$(count_installed "$SOURCE_DB")
drill_mods=$(count_installed "$DRILL")
src_tables=$(count_tables "$SOURCE_DB")
drill_tables=$(count_tables "$DRILL")

echo "installed modules: source=$src_mods drill=$drill_mods"
echo "tables:            source=$src_tables drill=$drill_tables"

if [[ "$src_mods" != "$drill_mods" || "$src_tables" != "$drill_tables" ]]; then
  echo "restore-drill: FAIL (counts differ)" >&2
  exit 1
fi
echo "restore-drill: OK"