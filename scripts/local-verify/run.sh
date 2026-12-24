#!/usr/bin/env bash
# Runs inside the container started by scripts/local-verify.sh. Not for direct use.
# Everything it writes, except the cached template, is in the container and goes with it.
set -euo pipefail
: "${INSTALL:?}" "${CORE_DEPS:?}" "${CACHE_KEY:?}" "${TEST_TAGS:?}" "${TIME_LIMIT:?}"

# stdin stays open for as long as local-verify.sh lives. When it ends, however it
# ends (also kill -9), stop everything here, so that no container is left behind.
exec 3<&0
( cat <&3 >/dev/null || true; kill -KILL -1 ) &
exec 3<&- </dev/null

STATE=/tmp/state
export PGDATA="$STATE/pg" PGHOST=/tmp PGUSER=odoo HOME=/tmp
PATH="$(ls -d /usr/lib/postgresql/*/bin | tail -1):$PATH"
TEMPLATE="/cache/$CACHE_KEY.tar"

start_db() {
  # The data is thrown away after the run, so it does not need to survive a crash.
  pg_ctl start -s -w -l /tmp/pg.log \
    -o "-k /tmp -c listen_addresses='' -c fsync=off -c full_page_writes=off -c synchronous_commit=off" \
    || { cat /tmp/pg.log; exit 1; }
}

run_odoo() {
  timeout --kill-after=10 "$TIME_LIMIT" odoo -c /dev/null -d test --db_host=/tmp --db_user=odoo \
    --data-dir="$STATE/data" --max-cron-threads=0 --workers=0 \
    --limit-time-real=0 --limit-time-cpu=0 --stop-after-init "$@"
}

if [[ -f "$TEMPLATE" ]]; then
  echo "local-verify: using the cached template database"
  tar -xf "$TEMPLATE" -C /tmp
else
  echo "local-verify: building the template database (first run for these Odoo modules)"
  mkdir -p "$STATE/data"
  initdb -U odoo -A trust -E UTF8 --locale=C.UTF-8 >/dev/null
  start_db
  createdb test
  run_odoo -i "$CORE_DEPS" --load-language=en_US,vi_VN --log-level=warn
  # As in production: Odoo formats dates in the language of the company.
  psql -q -d test -c "UPDATE res_partner SET lang = 'vi_VN' WHERE id IN (SELECT partner_id FROM res_company)"
  pg_ctl stop -s -w -m fast
  # Named last, so that an interrupted build never leaves a half template.
  tar -cf "$TEMPLATE.$$.tmp" -C /tmp state
  mv "$TEMPLATE.$$.tmp" "$TEMPLATE"
  find /cache -name '*.tmp' -mmin +60 -delete
  # Keep the four templates used most recently.
  ls -t /cache/*.tar | tail -n +5 | xargs -r rm -f
fi
touch "$TEMPLATE"
start_db

echo "local-verify: installing $INSTALL from the checkout and running $TEST_TAGS"
run_odoo -i "$INSTALL" --test-enable --test-tags="$TEST_TAGS" --log-level=test \
  --addons-path="$(python3 -c 'import odoo.addons.base as b, os; print(os.path.dirname(os.path.dirname(b.__file__)))'),/mnt/custom"
