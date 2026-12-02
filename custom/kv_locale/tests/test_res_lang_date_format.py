# -*- coding: utf-8 -*-

from datetime import date

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.kv_locale.models.tools import format_user_date

VI_VN_DATE_FORMAT = "%d/%m/%Y"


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