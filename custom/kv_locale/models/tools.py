# -*- coding: utf-8 -*-
"""User-visible date formatting aligned with ``res.lang`` (e.g. vi_VN ``%d/%m/%Y``)."""

from datetime import datetime

from odoo import fields
from odoo.tools.misc import format_date


def format_user_date(env, value, date_format=False):
    """Format a date for display using the active language's ``date_format``."""
    if not value:
        return ""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, str):
        value = fields.Date.to_date(value)
    return format_date(env, value, date_format=date_format)


def format_user_day_month(env, value):
    """Day and month without year (``dd/MM``)."""
    return format_user_date(env, value, date_format="dd/MM")