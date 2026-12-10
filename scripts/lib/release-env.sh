#!/usr/bin/env bash
# Shared helpers for immutable release deployment. Source this file; do not run it.
# Layout:
#   $KV_RELEASE_ROOT/runtime/releases/<release-id>/{custom,utils,manifest.json,release.tar.gz,release.sha256}
#   $KV_RELEASE_ROOT/runtime/envs/{staging,production}/current -> ../../releases/<release-id>
#   $KV_RELEASE_ROOT/backups/
set -euo pipefail

release_root() {
  printf '%s\n' "${KV_RELEASE_ROOT:-/home/debian1/kv-odoo-releases}"
}

release_runtime() {
  printf '%s\n' "$(release_root)/runtime"
}

release_releases() {
  printf '%s\n' "$(release_runtime)/releases"
}

release_configure_env() {
  local name="$1"
  ENV_NAME="$name"
  case "$name" in
    staging)
      ENV_DIR="$(release_runtime)/envs/staging"
      COMPOSE_DIR="/home/debian1/kv-odoo-19-upgrade"
      COMPOSE_PROJECT="kv-odoo-19-test"
      COMPOSE_CMD=(docker compose --project-directory "$COMPOSE_DIR" -p "$COMPOSE_PROJECT")
      DB="odoo_19_test"
      DB_CONTAINER="kv-odoo-19-test-db-1"
      ODOO_CONTAINER="kv-odoo-19-test-odoo-1"
      BASE_URL="http://127.0.0.1:8269"
      PUBLIC_URL=""
      ;;
    prod)
      ENV_DIR="$(release_runtime)/envs/production"
      COMPOSE_DIR="/home/debian1/kv-odoo-19-prod"
      COMPOSE_PROJECT="kv-odoo19-prod"
      COMPOSE_ENV="$COMPOSE_DIR/db-stack/deploy/.env"
      COMPOSE_CMD=(docker compose --project-directory "$COMPOSE_DIR" --env-file "$COMPOSE_ENV" -p "$COMPOSE_PROJECT")
      DB="odoo_19"
      DB_CONTAINER="kv-odoo-db-1"
      ODOO_CONTAINER="kv-odoo19-prod-odoo-1"
      BASE_URL="http://127.0.0.1:8069"
      PUBLIC_URL="https://hrmkienviet.ddns.net/web/login"  # REFUSE: read-only smoke target
      ;;
    *)
      echo "unknown environment: $name (expected staging|prod)" >&2
      return 2
      ;;
  esac
}

release_resolve_id() {
  local target="$1"
  python3 - "$(release_releases)" "$target" <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
target = sys.argv[2]
candidates = []
for manifest_path in root.glob("*/manifest.json"):
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        continue
    release_id = manifest.get("release_id") or manifest_path.parent.name
    sha = str(manifest.get("git_sha") or "")
    if release_id == target or (len(target) >= 6 and sha.startswith(target)):
        candidates.append(release_id)
if not candidates:
    sys.exit(0)
candidates.sort()
print(candidates[-1])
PY
}

release_verify() {
  local dir="$1"
  [[ -f "$dir/manifest.json" ]] || { echo "missing $dir/manifest.json" >&2; return 1; }
  [[ -f "$dir/release.tar.gz" ]] || { echo "missing $dir/release.tar.gz" >&2; return 1; }
  [[ -f "$dir/release.sha256" ]] || { echo "missing $dir/release.sha256" >&2; return 1; }
  jq empty "$dir/manifest.json"
  ( cd "$dir" && sha256sum -c --quiet release.sha256 )
}

release_manifest_get() {
  local manifest="$1" jq_filter="$2"
  jq -r "$jq_filter // empty" "$manifest"
}

release_changed_modules() {
  local old_manifest="$1" new_manifest="$2"
  python3 - "$old_manifest" "$new_manifest" <<'PY'
import json
import os
import sys

old = {}
if os.path.exists(sys.argv[1]):
    with open(sys.argv[1], encoding="utf-8") as fh:
        old = json.load(fh)
with open(sys.argv[2], encoding="utf-8") as fh:
    new = json.load(fh)
old_mods = old.get("modules") or {}
new_mods = new.get("modules") or {}
changed = []
for name, meta in sorted(new_mods.items()):
    previous = old_mods.get(name)
    if (
        not previous
        or previous.get("sha256") != meta.get("sha256")
        or previous.get("version") != meta.get("version")
    ):
        changed.append(name)
removed = sorted(set(old_mods) - set(new_mods))
if removed:
    print("removed modules (not uninstalled automatically): " + ", ".join(removed), file=sys.stderr)
print(",".join(changed))
PY
}

release_switch_current() {
  local env_dir="$1" release_id="$2"
  local tmp="$env_dir/.current.$$"
  mkdir -p "$env_dir"
  ln -sfn "../../releases/$release_id" "$tmp"
  mv -Tf "$tmp" "$env_dir/current"
}

release_http_code() {
  local url="$1"
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url" || true
}

release_wait_http() {
  local url="$1" timeout="${2:-120}" start code
  start="$(date +%s)"
  while :; do
    code="$(release_http_code "$url")"
    [[ "$code" == "200" ]] && return 0
    if (( $(date +%s) - start >= timeout )); then
      echo "REFUSE: $url did not return 200 within ${timeout}s (last=$code)" >&2
      return 1
    fi
    sleep 1
  done
}

release_need_container() {
  docker ps --format '{{.Names}}' | grep -qx "$1" || {
    echo "REFUSE: container '$1' is not running" >&2
    return 1
  }
}

release_preflight() {
  release_need_container "$ODOO_CONTAINER"
  release_need_container "$DB_CONTAINER"
  local code
  code="$(release_http_code "$BASE_URL/web/login")"
  [[ "$code" == "200" ]] || {
    echo "REFUSE: preflight $BASE_URL/web/login -> $code" >&2
    return 1
  }
}

release_check_window() {
  local hm
  hm="$(TZ=Asia/Ho_Chi_Minh date +%H%M)"
  echo "time (Asia/Ho_Chi_Minh): ${hm:0:2}:${hm:2}"
  if (( 10#$hm >= 1530 )) && [[ "${DEPLOY_ALLOW_LATE:-0}" != "1" ]]; then
    echo "REFUSE: past 15:30 Asia/Ho_Chi_Minh; attendance starts at 16:00." >&2
    return 2
  fi
}

release_backup_db() {
  local release_id="$1"
  local backup_dir
  backup_dir="$(release_root)/backups"
  mkdir -p "$backup_dir"
  local dump="$backup_dir/${DB}-pre-${release_id}-$(TZ=Asia/Ho_Chi_Minh date +%Y%m%d_%H%M%S).dump"
  echo "==> database dump: $dump" >&2
  docker exec "$DB_CONTAINER" bash -c "pg_dump -U \"\$POSTGRES_USER\" -d \"$DB\" -Fc" > "$dump"
  [[ -s "$dump" ]] || { echo "REFUSE: empty dump $dump" >&2; return 1; }
  local lines
  lines="$(docker exec -i "$DB_CONTAINER" pg_restore -l < "$dump" | wc -l)"
  (( lines > 0 )) || { echo "REFUSE: invalid dump $dump" >&2; return 1; }
  printf '%s\n' "$dump"
}

release_write_env_manifest() {
  local env_dir="$1" release_id="$2" git_sha="$3" previous="$4" modules_csv="$5" db_backup="$6" risk="$7" status="$8"
  local release_manifest="$(release_releases)/$release_id/manifest.json"
  [[ -f "$release_manifest" ]] || { echo "missing release manifest: $release_manifest" >&2; return 1; }
  mkdir -p "$env_dir"
  jq -n \
    --slurpfile rel "$release_manifest" \
    --arg release_id "$release_id" \
    --arg git_sha "$git_sha" \
    --arg previous "$previous" \
    --arg deployed_at "$(TZ=Asia/Ho_Chi_Minh date -Iseconds)" \
    --arg modules "$modules_csv" \
    --arg db_backup "$db_backup" \
    --arg risk "$risk" \
    --arg status "$status" \
    '{
      release_id: $release_id,
      git_sha: $git_sha,
      previous_release: $previous,
      deployed_at: $deployed_at,
      modules_updated: ($modules | split(",") | map(select(length > 0))),
      modules: ($rel[0].modules // {}),
      utils_sha256: ($rel[0].utils_sha256 // ""),
      db_backup: $db_backup,
      migration_risk: $risk,
      status: $status
    }' > "$env_dir/manifest.json"
}