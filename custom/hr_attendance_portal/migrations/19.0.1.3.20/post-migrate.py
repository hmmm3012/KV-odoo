# -*- coding: utf-8 -*-

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Backfill validating lot and cross-site flags on existing attendances."""
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    attendances = env["hr.attendance"].search([])
    if not attendances:
        return
    _logger.info("Recomputing cross-site fields on %s attendances", len(attendances))
    attendances._compute_cross_site_fields()
    cr.flush()