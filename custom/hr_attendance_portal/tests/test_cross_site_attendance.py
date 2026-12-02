# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import AttendancePortalMixin


@tagged("post_install", "-at_install")
class TestCrossSiteAttendance(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.lot_a = cls.department
        cls.location_b = cls.env["hr.attendance.location"].create({
            "name": "Lot B Gate",
            "latitude": 10.83,
            "longitude": 106.64,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.lot_b = cls.env["hr.department"].create({
            "name": "Lot B",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location_b.id,
        })
        cls.captain_a = new_test_user(
            cls.env,
            login="captain_lot_a",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain_a.hr_authorized_department_ids = cls.lot_a
        cls.captain_b = new_test_user(
            cls.env,
            login="captain_lot_b",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain_b.hr_authorized_department_ids = cls.lot_b
        cls.officer = new_test_user(
            cls.env,
            login="cross_site_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )

    def _cross_site_shift(self, hours=8):
        end = fields.Datetime.now()
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
            "in_department_id": self.lot_a.id,
            "in_location_id": self.lot_a.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": self.lot_b.id,
            "out_location_id": self.location_b.id,
        })
        return attendance

    def test_cross_site_flags_and_validating_lot(self):
        attendance = self._cross_site_shift()
        self.assertTrue(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_a)

    def _employee_day_hours(self, wizard, employee):
        payload = wizard._prepare_timesheet()
        for section in (
            payload["official_day"],
            payload["official_night"],
            payload["mobile_day"],
            payload["mobile_night"],
        ):
            for row in section:
                if row["employee"].id == employee.id:
                    return sum(row["days"])
        return 0.0

    def test_timesheet_follows_validating_lot_after_hr_transfer(self):
        attendance = self._cross_site_shift(hours=8)
        day = fields.Datetime.context_timestamp(
            self.env.user,
            attendance.check_in,
        ).date()
        lot_a_ids = {self.lot_a.id}
        lot_b_ids = {self.lot_b.id}
        location_a_ids = {self.lot_a.attendance_location_id.id}
        location_b_ids = {self.lot_b.attendance_location_id.id}
        Timesheet = self.env["hr.attendance.timesheet.wizard"]

        self.assertTrue(
            Timesheet._matches_site(attendance, lot_a_ids, location_a_ids)
        )
        self.assertFalse(
            Timesheet._matches_site(attendance, lot_b_ids, location_b_ids)
        )

        wizard_a = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain_a).create({
            "department_id": self.lot_a.id,
            "date_from": day,
            "date_to": day,
        })
        wizard_b = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain_b).create({
            "department_id": self.lot_b.id,
            "date_from": day,
            "date_to": day,
        })
        self.assertEqual(self._employee_day_hours(wizard_a, self.employee), 8.0)
        self.assertEqual(self._employee_day_hours(wizard_b, self.employee), 0.0)

        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.lot_b,
            "Payroll at checkout lot",
        )
        attendance.invalidate_recordset()

        self.assertFalse(
            Timesheet._matches_site(attendance, lot_a_ids, location_a_ids)
        )
        self.assertTrue(
            Timesheet._matches_site(attendance, lot_b_ids, location_b_ids)
        )
        self.assertEqual(self._employee_day_hours(wizard_a, self.employee), 0.0)
        self.assertEqual(self._employee_day_hours(wizard_b, self.employee), 8.0)

    def test_captain_a_can_deny_mirror_captain_b_cannot(self):
        attendance = self._cross_site_shift()
        captain_a_view = attendance.with_user(self.captain_a)
        captain_b_view = attendance.with_user(self.captain_b)
        self.assertTrue(captain_a_view.can_decide_session)
        self.assertEqual(captain_a_view.captain_visibility_role, "owner")
        self.assertFalse(captain_b_view.can_decide_session)
        self.assertEqual(captain_b_view.captain_visibility_role, "mirror")
        captain_a_view.action_deny_session("test deny")
        with self.assertRaises(AccessError):
            attendance.with_user(self.captain_b).action_deny_session("blocked")

    def test_hr_transfers_validating_lot_with_audit(self):
        attendance = self._cross_site_shift()
        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.lot_b,
            "GPS dispute",
        )
        self.assertEqual(attendance.validating_department_id, self.lot_b)
        self.assertEqual(attendance.validating_department_manual_id, self.lot_b)
        decision = attendance.hour_decision_ids.filtered(
            lambda item: item.decision_type == "transfer_validating"
        )
        self.assertTrue(decision)
        self.assertEqual(decision.validating_department_before_id, self.lot_a)
        self.assertEqual(decision.validating_department_after_id, self.lot_b)
        captain_b_view = attendance.with_user(self.captain_b)
        self.assertTrue(captain_b_view.can_decide_session)
        captain_a_view = attendance.with_user(self.captain_a)
        self.assertFalse(captain_a_view.can_decide_session)

    def test_write_out_department_recomputes_cross_site(self):
        end = fields.Datetime.now()
        start = end - timedelta(hours=4)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
            "in_department_id": self.lot_a.id,
        })
        self.assertFalse(attendance.is_cross_site)
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": self.lot_b.id,
        })
        self.assertTrue(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_a)