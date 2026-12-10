#!/usr/bin/env bash
# Deploy an immutable release to staging or production.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/release-env.sh
source "$SCRIPT_DIR/lib/release-env.sh"

ENV_NAME=""
TARGET=""
APPLY=0
YES_PROD=0
SKIP_BACKUP=0

usage() {
  cat <<'EOF'
Usage: scripts/release-deploy.sh <staging|prod> <release-id|git-sha> [options]
  --apply          switch the environment and run the update (default: dry-run)
  --yes-prod       required with --apply for production
  --skip-backup    skip the production database dump (not recommended)
  --dry-run        explicit dry-run
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --dry-run) APPLY=0; shift ;;
    --yes-prod) YES_PROD=1; shift ;;
    --skip-backup) SKIP_BACKUP=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *)
      if [[ -z "$ENV_NAME" ]]; then ENV_NAME="$1";
      elif [[ -z "$TARGET" ]]; then TARGET="$1";
      else echo "too many positional arguments: $1" >&2; exit 2; fi
      shift
      ;;
  esac
done

[[ -n "$ENV_NAME" && -n "$TARGET" ]] || { usage >&2; exit 2; }
release_configure_env "$ENV_NAME"
[[ "$ENV_NAME" != "prod" || -f "$COMPOSE_ENV" ]] || { echo "REFUSE: missing $COMPOSE_ENV" >&2; exit 1; }

RELEASE_ID="$(release_resolve_id "$TARGET")"
[[ -n "$RELEASE_ID" ]] || { echo "REFUSE: release not found: $TARGET" >&2; exit 1; }
RELEASE_DIR="$(release_releases)/$RELEASE_ID"
release_verify "$RELEASE_DIR"

MANIFEST="$RELEASE_DIR/manifest.json"
GIT_SHA="$(release_manifest_get "$MANIFEST" '.git_sha')"
RISK="$(release_manifest_get "$MANIFEST" '.migration_risk')"
RISK="${RISK:-unknown}"
OLD_MANIFEST="$ENV_DIR/manifest.json"
if [[ -f "$OLD_MANIFEST" ]]; then
  PREVIOUS_ID="$(release_manifest_get "$OLD_MANIFEST" '.release_id')"
else
  PREVIOUS_ID=""
fi
CHANGED_CSV="$(release_changed_modules "$OLD_MANIFEST" "$MANIFEST")"

echo "==> environment: $ENV_NAME"
echo "==> release: $RELEASE_ID ($GIT_SHA)"
echo "==> previous: ${PREVIOUS_ID:-none}"
echo "==> migration risk: $RISK"
echo "==> changed modules: ${CHANGED_CSV:-none (only non-module files changed)}"

if [[ "$APPLY" -eq 1 && "$RELEASE_ID" == "$PREVIOUS_ID" ]]; then
  echo "already deployed: $RELEASE_ID"
  exit 0
fi

if [[ "$ENV_NAME" == "prod" ]]; then
  release_check_window
  if [[ "$APPLY" -eq 1 && "$YES_PROD" -ne 1 ]]; then
    echo "REFUSE: production needs --apply --yes-prod" >&2
    exit 2
  fi
fi
release_preflight

DUMP=""
if [[ "$ENV_NAME" == "prod" && "$SKIP_BACKUP" -eq 0 ]]; then
  if [[ "$APPLY" -eq 1 ]]; then
    DUMP="$(release_backup_db "$RELEASE_ID")"
  else
    DUMP="$(release_root)/backups/${DB}-pre-${RELEASE_ID}-<timestamp>.dump"
  fi
fi

if [[ "$APPLY" -eq 0 ]]; then
  echo "DRY  switch $ENV_DIR/current -> ../../releases/$RELEASE_ID"
  [[ -n "$DUMP" ]] && echo "DRY  database dump: $DUMP"
  if [[ -n "$CHANGED_CSV" ]]; then
    echo "DRY  update: ${COMPOSE_CMD[*]} exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf -d $DB -u $CHANGED_CSV --i18n-overwrite --no-http --stop-after-init"
  else
    echo "DRY  update: skipped (no module changes)"
  fi
  if [[ "$ENV_NAME" == "prod" ]]; then
    echo "DRY  restart: docker restart $ODOO_CONTAINER"
  else
    echo "DRY  restart: ${COMPOSE_CMD[*]} restart odoo"
  fi
  echo "DRY  smoke: $BASE_URL/web/login $BASE_URL/attendance ${PUBLIC_URL:-}"
  exit 0
fi

mkdir -p "$ENV_DIR/history"
if [[ -f "$OLD_MANIFEST" ]]; then
  cp "$OLD_MANIFEST" "$ENV_DIR/history/$(TZ=Asia/Ho_Chi_Minh date +%Y%m%d_%H%M%S)-pre-${RELEASE_ID}.json"
fi

rollback_if_safe() {
  local reason="$1"
  echo "==> FAILED: $reason" >&2
  if [[ -n "$PREVIOUS_ID" && ( "$ENV_NAME" == "staging" || "$RISK" == "none" ) ]]; then
    echo "==> rolling back code to $PREVIOUS_ID" >&2
    release_switch_current "$ENV_DIR" "$PREVIOUS_ID"
    if [[ "$ENV_NAME" == "prod" ]]; then
      docker restart "$ODOO_CONTAINER" >/dev/null
    else
      "${COMPOSE_CMD[@]}" restart odoo >/dev/null
    fi
    release_wait_http "$BASE_URL/web/login" 120 || true
    release_write_env_manifest "$ENV_DIR" "$PREVIOUS_ID" "$(release_manifest_get "$(release_releases)/$PREVIOUS_ID/manifest.json" '.git_sha')" "" "" "" "$RISK" "rolled_back"
  else
    echo "==> automatic code rollback is not safe for migration_risk=$RISK" >&2
    [[ -n "$DUMP" ]] && echo "==> restore database dump before switching code: $DUMP" >&2
  fi
  exit 1
}

release_switch_current "$ENV_DIR" "$RELEASE_ID"

if [[ -n "$CHANGED_CSV" ]]; then
  echo "==> updating modules: $CHANGED_CSV"
  if ! "${COMPOSE_CMD[@]}" exec -T odoo python3 /opt/odoo/odoo-bin -c /etc/odoo/odoo.conf -d "$DB" -u "$CHANGED_CSV" --i18n-overwrite --no-http --stop-after-init </dev/null; then
    rollback_if_safe "module update failed"
  fi
else
  echo "==> no module changes; skipping -u"
fi

echo "==> restarting only the target Odoo container"
if [[ "$ENV_NAME" == "prod" ]]; then
  docker restart "$ODOO_CONTAINER" >/dev/null
else
  "${COMPOSE_CMD[@]}" restart odoo >/dev/null
fi
release_wait_http "$BASE_URL/web/login" 120 || rollback_if_safe "HTTP did not recover after restart"

smoke_failed=0
for url in "$BASE_URL/web/login" "$BASE_URL/attendance" "${PUBLIC_URL:-}"; do
  [[ -n "$url" ]] || continue
  code="$(release_http_code "$url")"
  echo "SMOKE $ENV_NAME $url -> $code"
  [[ "$code" == "200" ]] || smoke_failed=1
done
[[ "$smoke_failed" -eq 0 ]] || rollback_if_safe "smoke test failed"

release_write_env_manifest "$ENV_DIR" "$RELEASE_ID" "$GIT_SHA" "$PREVIOUS_ID" "$CHANGED_CSV" "$DUMP" "$RISK" "ok"
echo "==> deployed $RELEASE_ID to $ENV_NAME"
if [[ -n "$DUMP" ]]; then
  echo "==> database backup: $DUMP"
fi