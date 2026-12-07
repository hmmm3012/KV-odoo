# -*- coding: utf-8 -*-

from odoo import api, models

# Numeric day/month/year, zero-padded, four-digit year: 23/09/2026.
VI_VN_DATE_FORMAT = "%d/%m/%Y"


class ResLang(models.Model):
    _inherit = "res.lang"

    @api.model
    def _kv_apply_vi_vn_date_format(self):
        """Force Vietnamese dates to ``%d/%m/%Y``.

        ``base.lang_vi_VN`` comes from ``res.lang.csv``. On databases created
        before this Odoo version, that XML id is ``noupdate``, so a ``<record>``
        in this module does not rewrite ``date_format`` on ``-u``. Call this
        from data XML so every ``kv_locale`` upgrade applies the numeric format.
        Time-of-day fields are left unchanged.
        """
        langs = self.with_context(active_test=False).search([("code", "=", "vi_VN")])
        drifted = langs.filtered(lambda lang: lang.date_format != VI_VN_DATE_FORMAT)
        if drifted:
            drifted.write({"date_format": VI_VN_DATE_FORMAT})
        return True
