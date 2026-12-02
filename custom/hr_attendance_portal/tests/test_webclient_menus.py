# -*- coding: utf-8 -*-
"""Webclient menu smoke: load_menus and _visible_menu_ids by role.

Run with the agent-verify harness (full stack on a disposable DB; self-hosted):

  ./scripts/agent-verify.sh hr_attendance_portal

Or only this class:

  ./scripts/agent-verify.sh hr_attendance_portal
  # odoo-bin ... --test-tags=/hr_attendance_portal:TestWebclientMenus
"""
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "test_webclient_menus")
class TestWebclientMenus(TransactionCase):
    def _assert_menu_paths_ok(self, user):
        menu = self.env["ir.ui.menu"].with_user(user)
        visible = menu._visible_menu_ids(debug=False)
        self.assertIsInstance(visible, frozenset)
        self.assertGreater(len(visible), 0, f"no visible menus for {user.login}")
        loaded = menu.load_menus(debug=False)
        self.assertIsInstance(loaded, dict)
        self.assertIn("root", loaded)

    def test_admin_load_menus_and_visible_ids(self):
        admin = self.env.ref("base.user_admin")
        self._assert_menu_paths_ok(admin)

    def test_officer_load_menus_and_visible_ids(self):
        officer = new_test_user(
            self.env,
            login="webclient_menu_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        self._assert_menu_paths_ok(officer)

    def test_hr_officer_menu_hides_obsolete_needs_processing(self):
        """HR attendance officers should not see the legacy empty overtime queue."""
        officer = new_test_user(
            self.env,
            login="webclient_menu_officer_no_legacy_queue",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        legacy = self.env.ref("hr_attendance_portal.menu_hr_overtime_to_approve")
        session = self.env.ref("hr_attendance_portal.menu_site_captain_session")
        approved = self.env.ref("hr_attendance_portal.menu_hr_overtime_approved")
        visible = self.env["ir.ui.menu"].with_user(officer)._visible_menu_ids(debug=False)
        self.assertNotIn(legacy.id, visible)
        self.assertIn(session.id, visible)
        self.assertIn(approved.id, visible)

    def test_hr_officer_approved_action_uses_supervision_domain(self):
        officer = new_test_user(
            self.env,
            login="webclient_menu_officer_approved_domain",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        action = self.env.ref("hr_attendance_portal.action_hr_overtime_approved").with_user(officer)
        domain = action._get_action_dict()["domain"]
        self.assertIn(("overtime_state", "in", ("captain_reviewed", "captain_rejected", "hr_discrepancy")), domain)

    def test_site_captain_load_menus_and_visible_ids(self):
        captain = new_test_user(
            self.env,
            login="webclient_menu_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        self._assert_menu_paths_ok(captain)

    def test_site_captain_attendance_menu_reorder_layout(self):
        captain = new_test_user(
            self.env,
            login="webclient_menu_captain_reorder",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        Menu = self.env["ir.ui.menu"]
        more = self.env.ref("hr_attendance_portal.menu_hr_attendance_more")
        exception = self.env.ref("hr_attendance_portal.menu_site_captain_exception")
        off_parent = self.env.ref("hr_attendance_portal.menu_hr_department_off")
        valid = self.env.ref("hr_attendance_portal.menu_site_captain_attendance")
        session = self.env.ref("hr_attendance_portal.menu_site_captain_session")
        timesheet = self.env.ref("hr_attendance_portal.menu_hr_attendance_timesheet")
        approved = self.env.ref("hr_attendance_portal.menu_hr_overtime_approved")
        all_events = self.env.ref("hr_attendance_portal.menu_site_captain_event")
        offsystem = self.env.ref("hr_attendance_offsystem.menu_hr_offsystem_hub")
        self.assertEqual(exception.parent_id, more)
        self.assertEqual(off_parent.parent_id, more)
        self.assertEqual(offsystem.sequence, 50)
        self.assertLess(valid.sequence, session.sequence)
        self.assertLess(session.sequence, timesheet.sequence)
        self.assertLess(timesheet.sequence, approved.sequence)
        self.assertLess(approved.sequence, offsystem.sequence)
        self.assertLess(offsystem.sequence, all_events.sequence)
        self.assertLess(all_events.sequence, more.sequence)
        visible = Menu.with_user(captain)._visible_menu_ids(debug=False)
        self.assertIn(more.id, visible)
        self.assertIn(exception.id, visible)