# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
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


@tagged("post_install", "-at_install")
class TestAttendanceBridgeEditReason(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_captain_edit_days = 3
        cls.yard = cls.env["hr.department"].create({"name": "Reason Home Yard"})
        cls.other_yard = cls.env["hr.department"].create({"name": "Reason Other Yard"})
        cls.employee = cls.env["hr.employee"].create({
            "name": "Reason Employee",
            "emp_code": "KV-REASON-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="edit_reason_captain",
            name="Edit Reason Captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.yard.id])],
        })

    def test_captain_gets_specific_edit_block_code_and_clear_reason(self):
        bridge = self.env["hr.attendance.bridge"].with_user(self.captain)
        old_end = fields.Datetime.now() - timedelta(days=10)
        old = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": old_end - timedelta(hours=8),
            "in_department_id": self.yard.id,
            "out_department_id": self.yard.id,
        })
        old.with_context(attendance_original_punch=True).write({"check_out": old_end})
        # As the routes do: the row belongs to the captain, not to the superuser.
        old_row = bridge._serialize_attendance(bridge.env, old.with_user(self.captain))
        self.assertEqual(old_row["edit_block_code"], "outside_edit_window")
        self.assertEqual(
            old_row["edit_block_reason"],
            "Đã quá hạn sửa (chỉ sửa được trong 3 ngày). Ca này cần nhân sự xử lý.",
        )
        self.assertNotIn("cửa sổ sửa", old_row["edit_block_reason"])

        other = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": fields.Datetime.now() - timedelta(hours=2),
            "in_department_id": self.other_yard.id,
        })
        other_row = bridge._serialize_attendance(bridge.env, other.with_user(self.captain))
        self.assertEqual(other_row["edit_block_code"], "other_yard")
        self.assertEqual(
            other_row["edit_block_reason"],
            "Ca thuộc bãi khác, bạn không có quyền sửa.",
        )
