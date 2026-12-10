#!/usr/bin/env bash
# Switch an environment back to a previous immutable release.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/release-env.sh
source "$SCRIPT_DIR/lib/release-env.sh"

ENV_NAME=""
TARGET=""
APPLY=0
YES_PROD=0
ALLOW_RISK=0

usage() {
  cat <<'EOF'
Usage: scripts/release-rollback.sh <staging|prod> <release-id|git-sha> [options]
  --apply                  perform the rollback (default: dry-run)
  --yes-prod               required with --apply for production
  --allow-migration-risk   allow code-only rollback after schema/data migration
                             (database restore may still be required)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --dry-run) APPLY=0; shift ;;
    --yes-prod) YES_PROD=1; shift ;;
    --allow-migration-risk) ALLOW_RISK=1; shift ;;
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

RELEASE_ID="$(release_resolve_id "$TARGET")"
[[ -n "$RELEASE_ID" ]] || { echo "REFUSE: release not found: $TARGET" >&2; exit 1; }
RELEASE_DIR="$(release_releases)/$RELEASE_ID"
release_verify "$RELEASE_DIR"
GIT_SHA="$(release_manifest_get "$RELEASE_DIR/manifest.json" '.git_sha')"

OLD_MANIFEST="$ENV_DIR/manifest.json"
CURRENT_ID=""
CURRENT_RISK="none"
if [[ -f "$OLD_MANIFEST" ]]; then
  CURRENT_ID="$(release_manifest_get "$OLD_MANIFEST" '.release_id')"
  CURRENT_RISK="$(release_manifest_get "$OLD_MANIFEST" '.migration_risk')"
  CURRENT_RISK="${CURRENT_RISK:-none}"
fi

echo "==> environment: $ENV_NAME"
echo "==> current: ${CURRENT_ID:-none}"
echo "==> rollback to: $RELEASE_ID ($GIT_SHA)"
echo "==> current migration risk: $CURRENT_RISK"

if [[ "$CURRENT_ID" == "$RELEASE_ID" ]]; then
  echo "already on $RELEASE_ID"
  exit 0
fi

if [[ "$ENV_NAME" == "prod" ]]; then
  release_check_window
  if [[ "$APPLY" -eq 1 && "$YES_PROD" -ne 1 ]]; then
    echo "REFUSE: production rollback needs --apply --yes-prod" >&2
    exit 2
  fi
  if [[ "$CURRENT_RISK" != "none" && "$ALLOW_RISK" -ne 1 ]]; then
    echo "REFUSE: current release has migration_risk=$CURRENT_RISK; code-only rollback may be unsafe." >&2
    echo "Restore the pre-deploy database dump first, or pass --allow-migration-risk." >&2
    exit 2
  fi
fi
release_preflight

if [[ "$APPLY" -eq 0 ]]; then
  echo "DRY  switch $ENV_DIR/current -> ../../releases/$RELEASE_ID"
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
  cp "$OLD_MANIFEST" "$ENV_DIR/history/$(TZ=Asia/Ho_Chi_Minh date +%Y%m%d_%H%M%S)-rollback-to-${RELEASE_ID}.json"
fi

release_switch_current "$ENV_DIR" "$RELEASE_ID"
if [[ "$ENV_NAME" == "prod" ]]; then
  docker restart "$ODOO_CONTAINER" >/dev/null
else
  "${COMPOSE_CMD[@]}" restart odoo >/dev/null
fi
release_wait_http "$BASE_URL/web/login" 120

smoke_failed=0
for url in "$BASE_URL/web/login" "$BASE_URL/attendance" "${PUBLIC_URL:-}"; do
  [[ -n "$url" ]] || continue
  code="$(release_http_code "$url")"
  echo "SMOKE $ENV_NAME $url -> $code"
  [[ "$code" == "200" ]] || smoke_failed=1
done
[[ "$smoke_failed" -eq 0 ]] || { echo "REFUSE: smoke failed after rollback; inspect before retrying" >&2; exit 1; }

release_write_env_manifest "$ENV_DIR" "$RELEASE_ID" "$GIT_SHA" "$CURRENT_ID" "" "" "$CURRENT_RISK" "rolled_back"
echo "==> rolled back $ENV_NAME to $RELEASE_ID"