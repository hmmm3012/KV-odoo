# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestBridgeActionAliases(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.company.attendance_captain_edit_days = 5
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Bridge Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.department = cls.env["hr.department"].create({
            "name": "Bridge Lot Dept",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Bridge Alias Employee",
            "emp_code": "KV-BRIDGE-001",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.department.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="bridge_alias_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.department

    def _shift(self, hours=8):
        end = fields.Datetime.now() - timedelta(minutes=5)
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
            "in_department_id": self.department.id,
            "out_department_id": self.department.id,
            "in_location_id": self.location.id,
            "out_location_id": self.location.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
        })
        return attendance

    def _bridge(self):
        return self.env["hr.attendance.bridge"].with_user(self.captain)

    def _arguments(self, shift, hours, reason):
        bridge = self._bridge()
        work_date = bridge._attendance_local_day(shift)
        return {
            "emp_code": self.employee.emp_code,
            "date": fields.Date.to_string(work_date),
            "hours": hours,
            "reason": reason,
        }

    def test_action_type_and_method_normalization(self):
        bridge = self._bridge()
        self.assertEqual(
            bridge._canonical_action_type("attendance.set_recognized_hours"),
            "attendance.set_recognized_hours",
        )
        self.assertEqual(
            bridge._canonical_action_type("attendance.reduce_regular"),
            "attendance.set_recognized_hours",
        )
        self.assertEqual(
            bridge._canonical_method("action_set_recognized_hours"),
            "action_set_recognized_hours",
        )
        self.assertEqual(
            bridge._canonical_method("action_reduce_regular"),
            "action_set_recognized_hours",
        )
        self.assertEqual(bridge._canonical_action_type(None), "")
        self.assertEqual(bridge._canonical_method(123), "")

    def test_legacy_aliases_create_claim_and_execute(self):
        shift = self._shift(8)
        bridge = self._bridge()
        result = bridge.create_proposal({
            "action_type": "attendance.reduce_regular",
            "method": "action_reduce_regular",
            "arguments": self._arguments(shift, 6, "legacy alias"),
            "summary": "legacy alias proposal",
        })
        self.assertEqual(result["action_type"], "attendance.set_recognized_hours")
        proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(result["id"])
        )
        self.assertEqual(proposal.action_type, "attendance.set_recognized_hours")
        self.assertEqual(proposal.method, "action_set_recognized_hours")

        claimed = bridge.claim_proposal(proposal.id, {
            "idempotency_key": "legacy-claim",
            "method": "action_reduce_regular",
        })
        self.assertEqual(claimed["status"], "processing")
        self.assertEqual(claimed["method"], "action_set_recognized_hours")

        executed = bridge.execute_proposal(proposal.id, {
            "idempotency_key": "legacy-claim",
            "method": "action_reduce_regular",
        })
        self.assertEqual(executed["status"], "confirmed")
        self.assertEqual(executed["method"], "action_set_recognized_hours")
        self.assertAlmostEqual(shift.payroll_regular_hours, 6.0, places=4)

    def test_canonical_proposal_and_legacy_stored_record(self):
        shift = self._shift(8)
        bridge = self._bridge()
        result = bridge.create_proposal({
            "action_type": "attendance.set_recognized_hours",
            "arguments": self._arguments(shift, 10, "canonical alias"),
            "summary": "canonical proposal",
        })
        self.assertEqual(result["action_type"], "attendance.set_recognized_hours")
        proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(result["id"])
        )
        self.assertEqual(proposal.method, "action_set_recognized_hours")
        proposal.write({
            "action_type": "attendance.reduce_regular",
            "method": "action_reduce_regular",
        })

        claimed = bridge.claim_proposal(proposal.id, {
            "idempotency_key": "stored-legacy-claim",
            "method": "action_set_recognized_hours",
        })
        self.assertEqual(claimed["method"], "action_set_recognized_hours")
        executed = bridge.execute_proposal(proposal.id, {
            "idempotency_key": "stored-legacy-claim",
            "method": "action_set_recognized_hours",
        })
        self.assertEqual(executed["status"], "confirmed")
        self.assertAlmostEqual(shift.payroll_regular_hours, 8.0, places=4)
        self.assertAlmostEqual(shift.payroll_overtime_hours, 2.0, places=4)
        self.assertEqual(shift.overtime_state, "captain_reviewed")
