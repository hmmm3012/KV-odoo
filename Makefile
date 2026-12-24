# Harness shortcuts for the Odoo 19 custom tree.
# Never point these targets at production (kv-odoo) or Odoo 18 staging.

.PHONY: init local-verify verify test upgrade reset-db invariants xpath help feature-state module-map secrets freshness parity restore-drill deploy-staging-dry deploy-prod-dry

MODULE ?=

help:
	@echo "make init                 # ./init.sh (background health)"
	@echo "make local-verify MODULE=name  # tests in a local container (Docker)"
	@echo "make verify MODULE=name   # ./scripts/agent-verify.sh <module>"
	@echo "make test MODULE=name     # alias for verify"
	@echo "make upgrade MODULE=name  # alias for verify (upgrade+tests on a temp DB)"
	@echo "make reset-db             # ensure odoo_19_test_tpl exists"
	@echo "make invariants           # scripts/check-odoo19-invariants.py"
	@echo "make xpath                # xpath_check on the 77-module stack"

init:
	./init.sh

local-verify:
	@if [ -z "$(MODULE)" ]; then echo "Usage: make local-verify MODULE=hr_employee_kv"; exit 2; fi
	./scripts/local-verify.sh $(MODULE)

verify:
	@if [ -z "$(MODULE)" ]; then echo "Usage: make verify MODULE=hr_employee_kv"; exit 2; fi
	./scripts/agent-verify.sh $(MODULE)

test: verify

upgrade: verify

reset-db:
	./scripts/agent-reset-testdb.sh --ensure-template

invariants:
	python3 scripts/check-odoo19-invariants.py

xpath:
	./scripts/agent-verify.sh --skip-runtime $(if $(MODULE),$(MODULE),hr_employee_kv)

i18n:
	python3 scripts/check-i18n-vi.py

doc-drift:
	python3 scripts/check-doc-drift.py

cleanup:
	./scripts/cleanup.sh

feature-state:
	python3 scripts/check-feature-state.py

module-map:
	python3 scripts/check-module-map.py

secrets:
	python3 scripts/check-secrets.py

freshness:
	./scripts/check-template-freshness.sh

parity:
	./scripts/check-env-parity.sh

restore-drill:
	./scripts/restore-drill.sh

deploy-staging-dry:
	./scripts/deploy.sh staging --dry-run

deploy-prod-dry:
	./scripts/deploy.sh prod --dry-run
