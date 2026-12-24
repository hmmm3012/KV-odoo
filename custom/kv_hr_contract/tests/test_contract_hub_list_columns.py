# -*- coding: utf-8 -*-
"""Contract hub list: employee column order and hidden payroll columns."""
import re

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestContractHubListColumns(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not about attendance: with the portal installed, a new employee would need a
        # code for an attendance PIN.
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_attendance=True))

    def _hub_list_arch(self):
        return self.env.ref(
            "kv_hr_contract.kv_hr_version_list_view_contract_hub"
        ).get_combined_arch()

    def test_employee_name_follows_contract_number(self):
        arch = self._hub_list_arch()
        fields = re.findall(r'<field[^>]*name="([^"]+)"', arch)
        name_idx = fields.index("name")
        employee_idx = fields.index("employee_id")
        self.assertGreater(
            employee_idx,
            name_idx,
            "employee_id should appear after contract name (Số HĐ)",
        )
        self.assertEqual(fields.count("employee_id"), 1)

    def test_hides_structure_type_and_working_hours(self):
        arch = self._hub_list_arch()
        for field_name in ("structure_type_id", "resource_calendar_id"):
            tags = re.findall(
                rf'<field[^>]*name="{field_name}"[^>]*/?>',
                arch,
            )
            self.assertTrue(tags, f"{field_name} missing from hub list arch")
            for tag in tags:
                self.assertIn("column_invisible", tag, tag)

    def test_hub_action_uses_primary_list_view(self):
        action = self.env.ref("kv_hr_contract.action_kv_hr_contract_hub")
        list_binding = action.view_ids.filtered(lambda v: v.view_mode == "list")
        self.assertEqual(len(list_binding), 1)
        self.assertEqual(
            list_binding.view_id,
            self.env.ref("kv_hr_contract.kv_hr_version_list_view_contract_hub"),
        )

    def test_hub_list_opens_employee_contract_tab(self):
        arch = self._hub_list_arch()
        self.assertIn('action="action_kv_open_employee_contract"', arch)
        self.assertIn('type="object"', arch)

    def test_open_employee_contract_action(self):
        department = self.env["hr.department"].create({"name": "KV Hub"})
        employee = self.env["hr.employee"].create(
            {
                "name": "Nguyen Van Hub",
                "department_id": department.id,
            }
        )
        version = employee.version_id
        version.contract_date_start = fields.Date.today()
        action = version.action_kv_open_employee_contract()
        self.assertEqual(action["res_model"], "hr.employee")
        self.assertEqual(action["res_id"], employee.id)
        self.assertEqual(action["context"]["version_id"], version.id)
        self.assertTrue(action["context"]["kv_focus_payroll_tab"])