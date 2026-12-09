# -*- coding: utf-8 -*-

from datetime import date

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.kv_locale.models.res_lang import VI_VN_DATE_FORMAT
from odoo.addons.kv_locale.models.tools import format_user_date


@tagged("post_install", "-at_install")
class TestResLangDateFormat(TransactionCase):
    def test_vi_vn_data_uses_four_digit_year(self):
        lang = self.env.ref("base.lang_vi_VN")
        self.assertEqual(lang.date_format, VI_VN_DATE_FORMAT)

    def test_format_user_date_vi_slash_display(self):
        lang = self.env.ref("base.lang_vi_VN")
        lang.date_format = VI_VN_DATE_FORMAT
        self.env.user.lang = lang.code
        self.assertEqual(
            format_user_date(self.env, date(2026, 3, 30)),
            "30/03/2026",
        )
        self.assertEqual(
            format_user_date(self.env, date(2026, 9, 23)),
            "23/09/2026",
        )

    def test_upgrade_hook_rewrites_verbal_month_and_keeps_time(self):
        lang = self.env.ref("base.lang_vi_VN")
        time_format = lang.time_format
        lang.date_format = "%d %b %Y"
        self.env["res.lang"]._kv_apply_vi_vn_date_format()
        self.assertEqual(lang.date_format, VI_VN_DATE_FORMAT)
        # Odoo 19 removed res.lang.short_time_format; time_format is the only
        # time-of-day field left to preserve.
        self.assertEqual(lang.time_format, time_format)
        self.env.user.lang = lang.code
        displayed = format_user_date(self.env, date(2026, 9, 23))
        self.assertEqual(displayed, "23/09/2026")
        self.assertNotIn("thg", displayed)
