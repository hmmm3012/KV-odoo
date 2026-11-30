# -*- coding: utf-8 -*-
"""Employee form: stable Hợp đồng & Lương tab when employee has no HĐ."""
import re

from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEmployeeContractViewLayout(TransactionCase):
    def _employee_form_arch(self):
        return self.env.ref(
            "kv_hr_contract.view_hr_employee_form_kv_contract"
        ).get_combined_arch()

    def test_contract_end_label_always_visible(self):
        arch = self._employee_form_arch()
        label = re.search(
            r'<label[^>]*for="contract_date_end"[^>]*/>',
            arch,
        )
        self.assertIsNotNone(label, "Ngày kết thúc HĐ label missing from combined arch")
        self.assertNotIn("invisible", label.group(0))

    def test_contract_end_readonly_without_hđ(self):
        arch = self._employee_form_arch()
        self.assertIn('readonly="not kv_has_contract"', arch)
        end_tags = re.findall(r"<field[^>]*name=\"contract_date_end\"[^>]*/>", arch)
        self.assertTrue(end_tags)
        for tag in end_tags:
            self.assertNotIn('invisible="not kv_has_contract"', tag)