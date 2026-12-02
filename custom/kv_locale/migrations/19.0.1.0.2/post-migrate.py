# -*- coding: utf-8 -*-
"""Ensure vi_VN uses slash numeric dates after kv_locale data noupdate edge cases."""

import logging

_logger = logging.getLogger(__name__)

VI_VN_DATE_FORMAT = "%d/%m/%Y"


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    lang = env.ref("base.lang_vi_VN", raise_if_not_found=False)
    if not lang:
        _logger.warning("base.lang_vi_VN missing; skip date_format migration")
        return
    if lang.date_format != VI_VN_DATE_FORMAT:
        _logger.info(
            "Updating vi_VN date_format %r -> %r",
            lang.date_format,
            VI_VN_DATE_FORMAT,
        )
        lang.write({"date_format": VI_VN_DATE_FORMAT})