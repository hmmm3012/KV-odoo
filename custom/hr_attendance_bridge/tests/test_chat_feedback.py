# -*- coding: utf-8 -*-

from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError


@tagged("post_install", "-at_install")
class TestAttendanceBridgeChatFeedback(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.yard = cls.env["hr.department"].create({"name": "AEONBT"})
        cls.captain = new_test_user(
            cls.env,
            login="chat_feedback_captain",
            name="Captain Login",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.yard.id])],
        })
        cls.manager = new_test_user(
            cls.env,
            login="chat_feedback_hr_manager",
            name="HR Manager Login",
            groups="hr.group_hr_manager",
        )

    def test_captain_cannot_lookup_contracts(self):
        bridge = self.env["hr.attendance.bridge"].with_user(self.captain)
        with self.assertRaises(BridgeHttpError) as ctx:
            bridge.lookup_contracts({"name": "Nguyen Van A"})
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "forbidden")

    def test_hr_manager_can_lookup_contracts(self):
        bridge = self.env["hr.attendance.bridge"].with_user(self.manager)
        result = bridge.lookup_contracts({"name": "Nobody Matches This Name"})
        self.assertEqual(result, {"contracts": []})
