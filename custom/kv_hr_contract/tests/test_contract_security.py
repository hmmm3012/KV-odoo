# -*- coding: utf-8 -*-
"""Who may manage contracts on hr.version / employee payroll tab."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestContractSecurity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not about attendance: with the portal installed, a new employee would need a
        # code for an attendance PIN.
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_attendance=True))

    def test_hr_manager_can_set_contract_and_print(self):
        manager = new_test_user(
            self.env,
            login="kv_contract_hr_manager",
            groups="hr.group_hr_manager",
        )
        employee = self.env["hr.employee"].with_user(manager).create({
            "name": "KV TEST MANAGER CONTRACT",
        })
        employee.with_user(manager).write({
            "contract_date_start": date(2026, 1, 1),
            "contract_date_end": date(2026, 12, 31),
            "wage": 5_000_000,
        })
        self.assertTrue(employee.version_id.wage)
        action = employee.with_user(manager).action_kv_print_contract()
        self.assertIn("/contracts/pdf/", action.get("url") or "")

    def test_hr_officer_cannot_read_wage(self):
        officer = new_test_user(
            self.env,
            login="kv_contract_hr_officer",
            groups="hr.group_hr_user",
        )
        employee = self.env["hr.employee"].sudo().create({
            "name": "KV TEST OFFICER WAGE",
            "contract_date_start": date(2026, 1, 1),
            "wage": 5_000_000,
        })
        with self.assertRaises(AccessError):
            employee.with_user(officer).read(["wage"])

    def test_hr_officer_cannot_remove_contract(self):
        officer = new_test_user(
            self.env,
            login="kv_contract_hr_officer_rm",
            groups="hr.group_hr_user",
        )
        employee = self.env["hr.employee"].sudo().create({
            "name": "KV TEST OFFICER REMOVE",
            "contract_date_start": date(2026, 1, 1),
            "wage": 5_000_000,
        })
        with self.assertRaises(AccessError):
            employee.with_user(officer).action_kv_remove_contract()

    def test_hr_officer_cannot_assign_or_print(self):
        officer = new_test_user(
            self.env,
            login="kv_contract_hr_officer_act",
            groups="hr.group_hr_user",
        )
        employee = self.env["hr.employee"].sudo().create({
            "name": "KV TEST OFFICER ACT",
            "contract_date_start": date(2026, 1, 1),
            "wage": 5_000_000,
        })
        with self.assertRaises(AccessError):
            employee.with_user(officer).action_kv_assign_contract_number()
        with self.assertRaises(AccessError):
            employee.with_user(officer).action_kv_print_contract()

    def test_helper_accepts_hr_manager_group(self):
        manager = new_test_user(
            self.env,
            login="kv_contract_helper_mgr",
            groups="hr.group_hr_manager",
        )
        self.assertTrue(manager._kv_has_hr_contract_manager_access())
        officer = new_test_user(
            self.env,
            login="kv_contract_helper_off",
            groups="hr.group_hr_user",
        )
        self.assertFalse(officer._kv_has_hr_contract_manager_access())