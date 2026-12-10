#!/usr/bin/env bash
# Build an immutable release artifact from a committed git SHA.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
RELEASE_ROOT="${KV_RELEASE_ROOT:-/home/debian1/kv-odoo-releases}"
RUNTIME="$RELEASE_ROOT/runtime"
RELEASES="$RUNTIME/releases"
SHA=""
MIGRATION_RISK="unknown"
LABEL=""
ALLOW_DIRTY=0

usage() {
  cat <<'EOF'
Usage: scripts/release-build.sh <git-sha> [options]
  --migration-risk none|schema|data|unknown   default: unknown
  --label TEXT                               human label
  --allow-dirty                              allow a dirty worktree (artifact still uses SHA)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --migration-risk) MIGRATION_RISK="${2:?--migration-risk needs a value}"; shift 2 ;;
    --label) LABEL="${2:?--label needs a value}"; shift 2 ;;
    --allow-dirty) ALLOW_DIRTY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) [[ -z "$SHA" ]] || { echo "only one SHA is allowed" >&2; exit 2; }; SHA="$1"; shift ;;
  esac
done

[[ -n "$SHA" ]] || { usage >&2; exit 2; }
case "$MIGRATION_RISK" in none|schema|data|unknown) ;; *) echo "invalid migration risk: $MIGRATION_RISK" >&2; exit 2 ;; esac

git -C "$REPO" cat-file -e "${SHA}^{commit}" 2>/dev/null || { echo "REFUSE: not a commit: $SHA" >&2; exit 1; }
SHA_FULL="$(git -C "$REPO" rev-parse "${SHA}^{commit}")"
SHORT="$(git -C "$REPO" rev-parse --short=12 "$SHA_FULL")"
BRANCH="$(git -C "$REPO" rev-parse --abbrev-ref HEAD)"

if [[ "$ALLOW_DIRTY" -eq 0 && -n "$(git -C "$REPO" status --porcelain)" ]]; then
  echo "REFUSE: working tree is dirty; commit first or pass --allow-dirty" >&2
  exit 1
fi

mkdir -p "$RELEASES"
STAMP="$(TZ=Asia/Ho_Chi_Minh date +%Y%m%d-%H%M%S)"
RELEASE_ID="${STAMP}-${SHORT}"
if [[ -e "$RELEASES/$RELEASE_ID" ]]; then
  RELEASE_ID="${RELEASE_ID}-$$"
fi
CREATED_AT="$(TZ=Asia/Ho_Chi_Minh date -Iseconds)"
BUILT_BY="$(id -un)"

TMP="$(mktemp -d "$RELEASE_ROOT/.build-XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

echo "==> archiving $SHA_FULL"
git -C "$REPO" archive --format=tar "$SHA_FULL" custom utils | tar -xf - -C "$TMP"
[[ -d "$TMP/custom" ]] || { echo "REFUSE: archive has no custom/" >&2; exit 1; }
[[ -d "$TMP/utils" ]] || { echo "REFUSE: archive has no utils/" >&2; exit 1; }

python3 - "$TMP" "$SHA_FULL" "$SHORT" "$RELEASE_ID" "$MIGRATION_RISK" "$LABEL" "$CREATED_AT" "$BUILT_BY" "$BRANCH" <<'PY'
import hashlib
import json
import pathlib
import re
import sys

root = pathlib.Path(sys.argv[1])
sha_full, short, release_id, risk, label, created_at, built_by, branch = sys.argv[2:10]
custom = root / "custom"
modules = {}
version_re = re.compile(r'"version"\s*:\s*"([^"]+)"')
for module_dir in sorted(p for p in custom.iterdir() if p.is_dir()):
    manifest_file = module_dir / "__manifest__.py"
    if not manifest_file.is_file():
        continue
    text = manifest_file.read_text(encoding="utf-8", errors="replace")
    match = version_re.search(text)
    digest = hashlib.sha256()
    for path in sorted(p for p in module_dir.rglob("*") if p.is_file()):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        rel = path.relative_to(custom).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    modules[module_dir.name] = {
        "version": match.group(1) if match else "",
        "sha256": digest.hexdigest(),
    }

utils_dir = root / "utils"
utils_digest = hashlib.sha256()
for path in sorted(p for p in utils_dir.rglob("*") if p.is_file()):
    if "__pycache__" in path.parts or path.suffix == ".pyc":
        continue
    rel = path.relative_to(root).as_posix()
    utils_digest.update(rel.encode("utf-8"))
    utils_digest.update(b"\0")
    utils_digest.update(path.read_bytes())
    utils_digest.update(b"\0")

manifest = {
    "release_id": release_id,
    "git_sha": sha_full,
    "short_sha": short,
    "source_branch": branch,
    "label": label,
    "created_at": created_at,
    "created_by": built_by,
    "migration_risk": risk,
    "legacy_seed": False,
    "modules": modules,
    "utils_sha256": utils_digest.hexdigest(),
    "artifact_sha256": None,
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"modules: {len(modules)}")
PY

tar -C "$TMP" -czf "$TMP/release.tar.gz" custom utils
ARTIFACT_SHA="$(sha256sum "$TMP/release.tar.gz" | awk '{print $1}')"
jq --arg hash "$ARTIFACT_SHA" '.artifact_sha256 = $hash' "$TMP/manifest.json" > "$TMP/manifest.json.tmp"
mv "$TMP/manifest.json.tmp" "$TMP/manifest.json"

mkdir -p "$RELEASES/$RELEASE_ID"
tar -C "$RELEASES/$RELEASE_ID" -xzf "$TMP/release.tar.gz"
cp "$TMP/manifest.json" "$RELEASES/$RELEASE_ID/manifest.json"
cp "$TMP/release.tar.gz" "$RELEASES/$RELEASE_ID/release.tar.gz"
( cd "$RELEASES/$RELEASE_ID" && sha256sum release.tar.gz > release.sha256 )

echo "release_id=$RELEASE_ID"
echo "git_sha=$SHA_FULL"
echo "migration_risk=$MIGRATION_RISK"
echo "artifact_sha256=$ARTIFACT_SHA"
echo "path=$RELEASES/$RELEASE_ID"
jq -r '.modules | to_entries | map("  \(.key) \(.value.version) \(.value.sha256[0:12])") | .[]' "$RELEASES/$RELEASE_ID/manifest.json"