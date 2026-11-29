#!/usr/bin/env bash
# Tier 2 wrapper: Playwright headless login + web client smoke.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"

if [[ "${STAGING_HARNESS_WEB:-}" != "1" && "${HARNESS_WEB_FORCE:-}" != "1" ]]; then
  echo "SKIP (set STAGING_HARNESS_WEB=1 or pass via staging-verify.sh --web)"
  exit 0
fi

exec python3 "$REPO/scripts/staging-web-smoke.py" "$@"