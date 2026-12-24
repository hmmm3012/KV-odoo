# Immutable releases — staging and production

Both environments run the same code artifact from a git commit. They do **not** mount the working tree or a hand-copied `release/custom` folder.

## Layout

```text
/home/debian1/kv-odoo-releases/
├── runtime/
│   ├── releases/<release-id>/
│   │   ├── custom/
│   │   ├── utils/
│   │   ├── manifest.json
│   │   ├── release.tar.gz
│   │   └── release.sha256
│   └── envs/
│       ├── staging/current -> ../../releases/<release-id>
│       ├── staging/manifest.json
│       ├── production/current -> ../../releases/<release-id>
│       └── production/manifest.json
└── backups/
```

The compose mounts are:

- staging: `/home/debian1/kv-odoo-releases/runtime:/opt/odoo-release:ro`
- production: `/home/debian1/kv-odoo-releases/runtime:/opt/odoo-release:ro`

Odoo addons paths:

- staging: `/opt/odoo-release/envs/staging/current/custom`
- production: `/opt/odoo-release/envs/production/current/custom`

The `current` symlink is inside the mounted parent, so switching it and restarting the Odoo container is enough. Never edit a release directory after it is built.

## Build

```bash
cd /home/debian1/kv-odoo-19-upgrade/KV-odoo
./scripts/release-build.sh <git-sha> \
  --migration-risk none \
  --label "short description"
```

- refuses a dirty tree unless `--allow-dirty`
- extracts only `custom/` and `utils/` from the commit
- writes module versions and per-module hashes
- writes `release.tar.gz` + `release.sha256`
- sets `migration_risk`: `none`, `schema`, `data`, or `unknown`

## Before every deploy: runtime tests

PR checks on GitHub are static only. They do not install modules or run any Odoo test, so a green PR is not proof that the code works.

Before every deploy, to staging or production, run the runtime tests on the company server, on the exact commit being released:

```bash
./scripts/agent-verify.sh <module>   # each changed module
./scripts/agent-verify.sh --all      # or every custom module
```

The script tests the checkout it is run from, not the release that staging runs: it mounts `custom/` (or `--custom-root PATH`) read-only over the release and upgrades the module and its custom dependencies on the temporary database. So check out the commit first, and compare it with the last line of the output:

```text
agent-verify: PASS <module> at <full commit>
```

It fails when no test ran, when Odoo did not load the checkout, or when a test file is not imported. `+ uncommitted changes` after the commit means the result is not for that commit. `NOT CHECKED: ...` names a check that could not run on this machine; decide whether that matters before you deploy.

Do not deploy if this was not run or did not pass. `--skip-runtime` does not count. `release-deploy.sh` does not check this for you. Tests run on a temporary database, never on `odoo_19_test`.

## Deploy

Dry-run first:

```bash
./scripts/release-deploy.sh staging <release-id|sha>
./scripts/release-deploy.sh prod <release-id|sha> --dry-run
```

Apply:

```bash
./scripts/release-deploy.sh staging <release-id|sha> --apply
./scripts/release-deploy.sh prod <release-id|sha> --apply --yes-prod
```

Behavior:

- verifies the artifact hash
- compares module hashes with the environment’s current manifest
- `-u` only changed modules (or skips `-u` when none changed)
- switches the environment `current` symlink atomically
- restarts only the target Odoo container
- waits for HTTP 200 and runs smoke checks
- writes `envs/<env>/manifest.json` with previous release, changed modules, DB dump, and result

Production additionally:

- refuses at/after 15:30 Asia/Ho_Chi_Minh unless `DEPLOY_ALLOW_LATE=1`
- requires `--apply --yes-prod`
- takes a PostgreSQL dump under `backups/` before switching
- keeps the previous release in place as the code rollback target

`scripts/deploy.sh` is now a compatibility wrapper around `release-deploy.sh`; it requires a release id or git SHA.

## Rollback

```bash
./scripts/release-rollback.sh staging <release-id|sha> --apply
./scripts/release-rollback.sh prod <release-id|sha> --apply --yes-prod
```

The rollback is **code-only** and refuses a production release whose current manifest has `migration_risk != none` unless `--allow-migration-risk` is passed. For schema/data migrations, restore the pre-deploy database dump before switching code; code rollback alone is not a database rollback.

## Rules

- Run `./scripts/agent-verify.sh` on the company server before every deploy; PR checks are static only.
- Build only from a committed SHA; no working-tree or server-side edits.
- Staging and production may point at different releases.
- Promote the exact release ID that passed staging; do not rebuild for production.
- Bump the module version for every module change; the manifest hashes also catch missed bumps.
- New modules need `-i` manually; removed modules are reported but never uninstalled automatically.
- Keep the environment-specific `odoo.conf.template`, compose, `.env`, DB, and filestore separate.
- Do not run compose commands against the `kv-odoo` project; it owns the production DB container.