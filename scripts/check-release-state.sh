#!/usr/bin/env bash
# Read-only gate for the immutable release store.
# Exit 0: valid. 1: broken. 3: no release store on this machine, so nothing was checked.
set -euo pipefail

RUNTIME_ROOT="${KV_RELEASE_ROOT:-/home/debian1/kv-odoo-releases}/runtime"
if [[ ! -d "$RUNTIME_ROOT" ]]; then
  echo "check-release-state: NOT CHECKED: no release store on this machine"
  exit 3
fi

fail=0
for env in staging production; do
  env_dir="$RUNTIME_ROOT/envs/$env"
  current="$env_dir/current"
  if [[ ! -L "$current" ]]; then
    echo "FAIL: $current is not a symlink" >&2
    fail=1
    continue
  fi
  target="$(readlink -f "$current")"
  if [[ ! -d "$target" || ! -f "$target/manifest.json" || ! -f "$target/release.sha256" ]]; then
    echo "FAIL: $current does not resolve to a valid release: $target" >&2
    fail=1
    continue
  fi
  if ! ( cd "$target" && sha256sum -c --quiet release.sha256 ); then
    echo "FAIL: release hash mismatch: $target" >&2
    fail=1
    continue
  fi
  if [[ ! -f "$env_dir/manifest.json" ]]; then
    echo "FAIL: missing environment manifest: $env_dir/manifest.json" >&2
    fail=1
    continue
  fi
  release_id="$(jq -r '.release_id // empty' "$target/manifest.json")"
  env_release_id="$(jq -r '.release_id // empty' "$env_dir/manifest.json")"
  if [[ "$release_id" != "$env_release_id" ]]; then
    echo "FAIL: $env pointer is $release_id but env manifest says $env_release_id" >&2
    fail=1
    continue
  fi
  echo "OK: $env -> $release_id"
done

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "check-release-state: OK"