# -*- coding: utf-8 -*-

import logging

from odoo.tools import sql

_logger = logging.getLogger(__name__)

OLD_DEFAULT_UNIQ_NAMES = (
    "hr_attendance_daily_allowance_default_department_type_uniq",
    "hr_attendance_daily_allowance_default__department_type_uniq",
)


def migrate(cr, version):
    """Allow several default employees per allowance type at one lot."""
    for name in OLD_DEFAULT_UNIQ_NAMES:
        sql.drop_constraint(cr, "hr_attendance_daily_allowance_default", name)
        _logger.info("Dropped obsolete default allowance constraint %s if present", name)