# -*- coding: utf-8 -*-
"""HR contracts hub menu visibility (manager only, per PR #51)."""
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestContractHubMenu(TransactionCase):
    def test_menu_xml_id_exists(self):
        menu = self.env.ref("kv_hr_contract.menu_kv_hr_contract_hub")
        self.assertEqual(menu.name, "Hợp đồng")
        self.assertEqual(menu.action.id, self.env.ref("kv_hr_contract.action_kv_hr_contract_hub").id)

    def test_hr_manager_sees_contract_hub_menu(self):
        manager = new_test_user(
            self.env,
            login="kv_contract_hub_mgr",
            groups="hr.group_hr_manager",
        )
        menu = self.env.ref("kv_hr_contract.menu_kv_hr_contract_hub")
        visible = self.env["ir.ui.menu"].with_user(manager)._visible_menu_ids()
        self.assertIn(menu.id, visible)

    def test_hr_officer_does_not_see_contract_hub_menu(self):
        officer = new_test_user(
            self.env,
            login="kv_contract_hub_off",
            groups="hr.group_hr_user",
        )
        menu = self.env.ref("kv_hr_contract.menu_kv_hr_contract_hub")
        visible = self.env["ir.ui.menu"].with_user(officer)._visible_menu_ids()
        self.assertNotIn(menu.id, visible)

    def test_hub_action_limits_to_real_contracts(self):
        action = self.env.ref("kv_hr_contract.action_kv_hr_contract_hub")
        domain = safe_eval(action.domain or "[]")
        self.assertIn(("contract_date_start", "!=", False), domain)
        self.assertIn(("employee_id", "!=", False), domain)