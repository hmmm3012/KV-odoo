# -*- coding: utf-8 -*-
"""Menu smoke for hr_attendance_offsystem (captain offsystem hub). See also portal tests.

  ./scripts/agent-verify.sh hr_attendance_offsystem
"""
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "test_webclient_menus")
class TestOffsystemWebclientMenus(TransactionCase):
    def test_captain_menu_override_does_not_break_visible_ids(self):
        captain = new_test_user(
            self.env,
            login="offsystem_webclient_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        menu = self.env["ir.ui.menu"].with_user(captain)
        visible = menu._visible_menu_ids(debug=False)
        self.assertIsInstance(visible, frozenset)
        menu.load_menus(debug=False)

    def test_attendance_officer_sees_offsystem_hub_menu(self):
        officer = new_test_user(
            self.env,
            login="offsystem_webclient_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        hub = self.env.ref("hr_attendance_offsystem.menu_hr_offsystem_hub")
        visible = self.env["ir.ui.menu"].with_user(officer)._visible_menu_ids(debug=False)
        self.assertIn(hub.id, visible)