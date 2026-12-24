# Test-only image for scripts/local-verify.sh: official Odoo 19 plus a PostgreSQL
# server, so one container holds the whole run and removing it removes everything.
ARG BASE=odoo:19
FROM ${BASE}
USER root
# The base image has a newer PostgreSQL client from another package source, which
# blocks Ubuntu's server package. Replace the client with Ubuntu's.
RUN apt-get update \
 && apt-get install -y --no-install-recommends --allow-downgrades \
      postgresql-16 postgresql-client-common/noble-updates postgresql-client/noble-updates \
      postgresql-common/noble-updates postgresql-client-19- \
 && rm -rf /var/lib/apt/lists/* \
 && pip3 install --no-cache-dir --break-system-packages pdfrw==0.4
RUN mkdir /cache && chown odoo:odoo /cache
USER odoo
ENTRYPOINT []
