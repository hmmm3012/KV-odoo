# -*- coding: utf-8 -*-

from datetime import date

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.kv_locale.models.tools import format_user_date


@tagged("post_install", "-at_install")
class TestUserDateFormat(TransactionCase):
    def test_vi_locale_uses_four_digit_year(self):
        lang = self.env.ref("base.lang_vi_VN")
        lang.date_format = "%d/%m/%Y"
        self.env.user.lang = lang.code
        self.assertEqual(format_user_date(self.env, date(2026, 3, 5)), "05/03/2026")