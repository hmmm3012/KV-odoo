# -*- coding: utf-8 -*-
"""Archive (departure) wizard: hide contract close when employee has no HĐ."""
from datetime import date

from odoo import Command
from odoo.tests import Form
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDepartureWizardArchive(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not about attendance: with the portal installed, a new employee would need a
        # code for an attendance PIN.
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_attendance=True))

    def _wizard_view_arch(self):
        return self.env.ref("hr.hr_departure_wizard_view_form").get_combined_arch()

    def test_kv_has_contract_false_without_start_or_number(self):
        employee = self.env["hr.employee"].create({"name": "KV ARCHIVE NO HĐ"})
        self.assertFalse(employee.kv_has_contract)

    def test_kv_has_contract_true_with_start_date(self):
        employee = self.env["hr.employee"].create({"name": "KV ARCHIVE WITH HĐ"})
        employee.write({
            "contract_date_start": date(2026, 1, 1),
            "wage": 1,
        })
        self.assertTrue(employee.kv_has_contract)

    def test_departure_view_hides_contract_controls_without_contract(self):
        arch = self._wizard_view_arch()
        self.assertEqual(arch.count('name="set_date_end"'), 1)
        self.assertIn('invisible="not kv_has_contract"', arch)
        self.assertIn('string="Ngày kết thúc hợp đồng"', arch)
        self.assertIn('string="Đóng hợp đồng"', arch)

    def test_departure_wizard_defaults_no_close_without_contract(self):
        employee = self.env["hr.employee"].create({"name": "KV ARCHIVE WIZ DEFAULT"})
        with Form(
            self.env["hr.departure.wizard"].with_context(active_id=employee.id)
        ) as wizard:
            self.assertFalse(wizard.kv_has_contract)
            self.assertFalse(wizard.set_date_end)

    def test_departure_applies_contract_end_when_requested(self):
        employee = self.env["hr.employee"].create({"name": "KV ARCHIVE CLOSE HĐ"})
        employee.write({
            "contract_date_start": date(2026, 1, 1),
            "wage": 1,
        })
        reason = self.env["hr.departure.reason"].search([], limit=1)
        wizard = self.env["hr.departure.wizard"].create({
            "employee_ids": [Command.link(employee.id)],
            "departure_reason_id": reason.id,
            "departure_date": date(2026, 6, 30),
            "set_date_end": True,
        })
        wizard.with_context(employee_termination=True).action_register_departure()
        self.assertFalse(employee.active)
        self.assertEqual(employee.version_id.contract_date_end, date(2026, 6, 30))