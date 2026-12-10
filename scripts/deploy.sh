#!/usr/bin/env bash
# Compatibility wrapper. Deploys an immutable release artifact.
# New workflow: build a release, then deploy it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
exec "$SCRIPT_DIR/release-deploy.sh" "$@"