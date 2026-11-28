# -*- coding: utf-8 -*-
"""Menu smoke for hr_attendance_kpi (captain KPI hub). See also portal tests.

  ./scripts/agent-verify.sh hr_attendance_kpi
"""
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "test_webclient_menus")
class TestKpiWebclientMenus(TransactionCase):
    def test_captain_menu_override_does_not_break_visible_ids(self):
        captain = new_test_user(
            self.env,
            login="kpi_webclient_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        menu = self.env["ir.ui.menu"].with_user(captain)
        visible = menu._visible_menu_ids(debug=False)
        self.assertIsInstance(visible, frozenset)
        menu.load_menus(debug=False)