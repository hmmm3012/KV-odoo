#!/usr/bin/env bash
# Deploy KV-odoo custom code to staging (kv-odoo-19-test) or production.
# Dry-run by default. Production requires --apply --yes-prod and a pre-15:30 window.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
SRC_CUSTOM="$REPO/custom"
UPGRADE_DIR="${KV_ODOO19_UPGRADE_DIR:-/home/debian1/kv-odoo-19-upgrade}"
STAGE_PROJECT="kv-odoo-19-test"
STAGE_DB="odoo_19_test"
STAGE_CONTAINER="kv-odoo-19-test-odoo-1"
STAGE_DB_CONTAINER="kv-odoo-19-test-db-1"
PROD_ROOT="${KV_ODOO19_PROD_DIR:-/home/debian1/kv-odoo-19-prod}"
PROD_PROJECT="kv-odoo19-prod"
PROD_ENV="$PROD_ROOT/db-stack/deploy/.env"
PROD_DB="odoo_19"
PROD_CONTAINER="kv-odoo19-prod-odoo-1"
PROD_DB_CONTAINER="kv-odoo-db-1"
# REFUSE: this path is only used to run a read-only pg_dump; never down/stop project kv-odoo.
BACKUP_CWD="/home/debian1/KV-odoo/deploy"  # REFUSE: read-only pg_dump only; never down/stop project kv-odoo
BACKUP_SCRIPT="/home/debian1/KV-odoo/deploy/scripts/backup-docker.sh"  # REFUSE: read-only pg_dump only
BACKUP_DIR="/mnt/backup/odoo-daily"
# REFUSE: production URL is a read-only smoke target, never a command target.
PUBLIC_PROD="https://hrmkienviet.ddns.net/web/login"  # REFUSE: read-only smoke target

ENV=""
APPLY=0
YES_PROD=0
MODULES=""
SKIP_BACKUP=0

usage() {
  cat <<'EOF'
Usage: scripts/deploy.sh staging|prod [options]

  --apply          actually change the target (default: dry-run)
  --modules a,b    modules to update (default: all custom modules)
  --yes-prod       required together with --apply for production
  --skip-backup    skip the pre-deploy database dump (not recommended)
  -h, --help

Production refuses at/after 15:30 Asia/Ho_Chi_Minh unless DEPLOY_ALLOW_LATE=1.
It only runs -u in the live container and restarts kv-odoo19-prod-odoo-1.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    staging|prod) ENV="$1"; shift ;;
    --apply) APPLY=1; shift ;;
    --dry-run) APPLY=0; shift ;;
    --yes-prod) YES_PROD=1; shift ;;
    --skip-backup) SKIP_BACKUP=1; shift ;;
    --modules)
      MODULES="${2:?--modules needs a value}"
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done
[[ -n "$ENV" ]] || { usage; exit 2; }

# --- modules -------------------------------------------------------------
all_modules=()
for d in "$SRC_CUSTOM"/*/; do
  [[ -f "$d/__manifest__.py" ]] || continue
  all_modules+=("$(basename "$d")")
done
if [[ -z "$MODULES" || "$MODULES" == "all" ]]; then
  MODULES="$(IFS=,; echo "${all_modules[*]}")"
fi
IFS=',' read -r -a mods <<< "$MODULES"
for m in "${mods[@]}"; do
  [[ -d "$SRC_CUSTOM/$m" ]] || { echo "unknown module: $m" >&2; exit 2; }
done
MODCSV="$(IFS=,; echo "${mods[*]}")"

# --- helpers -------------------------------------------------------------
need_container() {
  docker ps --format '{{.Names}}' | grep -qx "$1" || {
    echo "REFUSE: container '$1' is not running" >&2
    exit 1
  }
}

http_code() {
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1" || true
}

preflight() {
  local url="$1"
  local code
  code="$(http_code "$url")"
  [[ "$code" == "200" ]] || {
    echo "REFUSE: preflight $url -> $code (fix the environment first)" >&2
    exit 1
  }
}

smoke() {
  local label="$1"; shift
  local failed=0 url code
  for url in "$@"; do
    code="$(http_code "$url")"
    echo "SMOKE $label $url -> $code"
    [[ "$code" == "200" ]] || failed=1
  done
  return "$failed"
}

wait_http() {
  local url="$1" timeout="${2:-120}" start code
  start="$(date +%s)"
  while :; do
    code="$(http_code "$url")"
    [[ "$code" == "200" ]] && return 0
    if (( $(date +%s) - start >= timeout )); then
      echo "REFUSE: $url did not return 200 within ${timeout}s (last=$code)" >&2
      return 1
    fi
    sleep 1
  done
}

check_window() {
  local hm
  hm="$(TZ=Asia/Ho_Chi_Minh date +%H%M)"
  echo "time (Asia/Ho_Chi_Minh): ${hm:0:2}:${hm:2}"
  if (( 10#$hm >= 1530 )) && [[ "${DEPLOY_ALLOW_LATE:-0}" != "1" ]]; then
    echo "REFUSE: past 15:30 Asia/Ho_Chi_Minh; attendance starts at 16:00. Set DEPLOY_ALLOW_LATE=1 only with explicit approval." >&2
    exit 2
  fi
}

# --- staging -------------------------------------------------------------
deploy_staging() {
  need_container "$STAGE_CONTAINER"
  need_container "$STAGE_DB_CONTAINER"
  preflight "http://127.0.0.1:8269/web/login"
  echo "==> staging: $STAGE_PROJECT / $STAGE_DB"
  echo "==> modules: $MODCSV"

  local cmd=(docker compose --project-directory "$UPGRADE_DIR" -p "$STAGE_PROJECT"
    exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf
    -d "$STAGE_DB" -u "$MODCSV" --no-http --stop-after-init)

  if [[ "$APPLY" -eq 0 ]]; then
    echo "DRY  ${cmd[*]}"
    echo "DRY  docker compose --project-directory $UPGRADE_DIR -p $STAGE_PROJECT restart odoo"
    echo "DRY  psql ... < $UPGRADE_DIR/scripts/rehearsal-resanitize.sql"
    echo "DRY  curl http://127.0.0.1:8269/web/login and /attendance"
    return 0
  fi

  echo "==> running -u (code is bind-mounted; no rsync needed for staging)"
  "${cmd[@]}" </dev/null
  echo "==> restarting only the staging odoo container"
  docker compose --project-directory "$UPGRADE_DIR" -p "$STAGE_PROJECT" restart odoo
  wait_http "http://127.0.0.1:8269/web/login" 120
  if [[ -f "$UPGRADE_DIR/scripts/rehearsal-resanitize.sql" ]]; then
    docker exec -i "$STAGE_DB_CONTAINER" bash -c 'psql -U "$POSTGRES_USER" -d odoo_19_test' \
      < "$UPGRADE_DIR/scripts/rehearsal-resanitize.sql" >/dev/null
  fi
  smoke "staging" "http://127.0.0.1:8269/web/login" "http://127.0.0.1:8269/attendance"
}

# --- production ----------------------------------------------------------
deploy_prod() {
  if [[ "$APPLY" -eq 1 && "$YES_PROD" -ne 1 ]]; then
    echo "REFUSE: production needs --apply --yes-prod" >&2
    exit 2
  fi
  check_window
  need_container "$PROD_CONTAINER"
  need_container "$PROD_DB_CONTAINER"
  preflight "http://127.0.0.1:8069/web/login"
  [[ -f "$PROD_ENV" ]] || { echo "REFUSE: missing $PROD_ENV" >&2; exit 1; }

  echo "==> production: $PROD_PROJECT / $PROD_DB"
  echo "==> modules: $MODCSV"
  local stamp; stamp="$(date +%Y%m%d_%H%M%S)"

  if [[ "$APPLY" -eq 0 ]]; then
    echo "DRY  DB_NAME=$PROD_DB BACKUP_DIR=$BACKUP_DIR $BACKUP_SCRIPT --no-filestore"
    echo "DRY  cp -a $PROD_ROOT/release/custom $PROD_ROOT/release/custom.backup-pre-deploy-$stamp"
    echo "DRY  rsync -a --delete --exclude __pycache__ --exclude '*.pyc' $SRC_CUSTOM/ $PROD_ROOT/release/custom/"
    echo "DRY  docker compose -p $PROD_PROJECT --env-file $PROD_ENV -f $PROD_ROOT/docker-compose.yml exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf -d $PROD_DB -u $MODCSV --no-http --stop-after-init"
    echo "DRY  docker restart $PROD_CONTAINER"
    echo "DRY  wait for http://127.0.0.1:8069/web/login = 200"
    return 0
  fi

  if [[ "$SKIP_BACKUP" -eq 0 ]]; then
    echo "==> database dump ($PROD_DB)"
    ( cd "$BACKUP_CWD" && \
      DB_NAME="$PROD_DB" BACKUP_DIR="$BACKUP_DIR" KEEP_DAYS=7 \
      "$BACKUP_SCRIPT" --no-filestore )
  else
    echo "WARN: --skip-backup set; no database dump taken"
  fi

  echo "==> custom backup: release/custom.backup-pre-deploy-$stamp"
  cp -a "$PROD_ROOT/release/custom" "$PROD_ROOT/release/custom.backup-pre-deploy-$stamp"

  local rsync_log; rsync_log="$(mktemp)"
  echo "==> rsync dry-run"
  rsync -ani --delete --exclude '__pycache__' --exclude '*.pyc' \
    "$SRC_CUSTOM/" "$PROD_ROOT/release/custom/" | tee "$rsync_log"
  echo "==> rsync apply"
  rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' \
    "$SRC_CUSTOM/" "$PROD_ROOT/release/custom/"

  local t_update t0 downtime code
  t_update="$(date +%s)"
  echo "==> -u inside the running container (HTTP stays up; only the final restart drops it)"
  docker compose -p "$PROD_PROJECT" --env-file "$PROD_ENV" -f "$PROD_ROOT/docker-compose.yml" \
    exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf \
    -d "$PROD_DB" -u "$MODCSV" --no-http --stop-after-init </dev/null
  echo "==> -u took $(( $(date +%s) - t_update ))s"

  t0="$(date +%s)"
  docker restart "$PROD_CONTAINER"
  wait_http "http://127.0.0.1:8069/web/login" 120
  downtime=$(( $(date +%s) - t0 ))
  echo "==> downtime: ${downtime}s"

  {
    echo "deployed_at=$(date -Iseconds)"
    echo "git_sha=$(git -C "$REPO" rev-parse HEAD)"
    echo "modules=$MODCSV"
    echo "rsync_changes=$(wc -l < "$rsync_log")"
    echo "downtime_seconds=$downtime"
  } > "$PROD_ROOT/release/MANIFEST"
  rm -f "$rsync_log"

  smoke "prod" "http://127.0.0.1:8069/web/login" "http://127.0.0.1:8069/attendance" "$PUBLIC_PROD"
}

case "$ENV" in
  staging) deploy_staging ;;
  prod) deploy_prod ;;
esac