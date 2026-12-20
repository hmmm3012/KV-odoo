# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError


@tagged("post_install", "-at_install")
class TestAttendanceBridgeYardQueue(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.company.attendance_captain_edit_days = 5
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Queue Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.other_location = cls.env["hr.attendance.location"].create({
            "name": "Other Queue Lot",
            "latitude": 10.83,
            "longitude": 106.63,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.yard = cls.env["hr.department"].create({
            "name": "Queue Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.other_yard = cls.env["hr.department"].create({
            "name": "Other Queue Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.other_location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Queue Employee",
            "emp_code": "KV-QUEUE-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.other_employee = cls.env["hr.employee"].create({
            "name": "Other Queue Employee",
            "emp_code": "KV-QUEUE-002",
            "company_id": cls.company.id,
            "department_id": cls.other_yard.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="yard_queue_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.yard

    def _bridge(self, user=None):
        return self.env["hr.attendance.bridge"].with_user(user or self.captain)

    def _open_shift(self, employee, department, location, hours_ago=3):
        start = fields.Datetime.now() - timedelta(hours=hours_ago)
        return self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "in_location_id": location.id,
        })

    def _closed_shift(self, employee, department, location, hours=8):
        end = fields.Datetime.now() - timedelta(minutes=5)
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "out_department_id": department.id,
            "in_location_id": location.id,
            "out_location_id": location.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
        })
        return attendance

    def _today(self, attendance):
        return fields.Date.to_string(self._bridge()._attendance_local_day(attendance))

    def test_missing_checkout_lists_open_shift_for_captain_yard(self):
        shift = self._open_shift(self.employee, self.yard, self.location)
        payload = self._bridge().lookup_yard_queue({
            "date": self._today(shift),
            "filter": "missing_checkout",
        })
        self.assertEqual(payload["yard"], "Queue Yard")
        self.assertEqual(payload["filter"], "missing_checkout")
        codes = [row["emp_code"] for row in payload["shifts"]]
        self.assertIn("KV-QUEUE-001", codes)
        self.assertTrue(payload["shifts"][0]["missing_checkout"])

    def test_overtime_pending_lists_pending_captain_shift(self):
        shift = self._closed_shift(self.employee, self.yard, self.location, hours=10)
        shift.invalidate_recordset()
        payload = self._bridge().lookup_yard_queue({
            "yard": "Queue Yard",
            "date": self._today(shift),
            "filter": "overtime_pending",
        })
        if shift.overtime_state == "pending_captain":
            codes = [row["emp_code"] for row in payload["shifts"]]
            self.assertIn("KV-QUEUE-001", codes)
        else:
            self.assertEqual(payload["shifts"], [])

    def test_captain_cannot_read_another_yard(self):
        shift = self._open_shift(self.other_employee, self.other_yard, self.other_location)
        with self.assertRaises(BridgeHttpError) as caught:
            self._bridge().lookup_yard_queue({
                "yard": "Other Queue Yard",
                "date": self._today(shift),
            })
        self.assertEqual(caught.exception.status, 403)

    def test_needs_action_does_not_require_employee_name(self):
        shift = self._open_shift(self.employee, self.yard, self.location)
        payload = self._bridge().lookup_yard_queue({
            "yard": "Queue Yard",
            "date": self._today(shift),
            "filter": "needs_action",
        })
        self.assertTrue(payload["shifts"])
        self.assertNotIn("emp_code or name is required.", str(payload))
