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
      g++ make python3-dev tesseract-ocr tesseract-ocr-vie \
 && rm -rf /var/lib/apt/lists/*
# The requirements.txt files of our modules, joined by local-verify.sh. The compiler
# above is for a package that has no ready-made build for ARM.
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt
RUN mkdir /cache && chown odoo:odoo /cache
USER odoo
ENTRYPOINT []
