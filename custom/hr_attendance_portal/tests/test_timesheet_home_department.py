# -*- coding: utf-8 -*-

from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import AttendancePortalMixin


@tagged("post_install", "-at_install")
class TestTimesheetHomeDepartment(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.lot = cls.department
        cls.other_location = cls.env["hr.attendance.location"].create({
            "name": "Other Lot Gate",
            "latitude": 10.84,
            "longitude": 106.65,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.other_lot = cls.env["hr.department"].create({
            "name": "Other Parking Lot",
            "company_id": cls.company.id,
            "attendance_location_id": cls.other_location.id,
        })
        cls.office = cls.env["hr.department"].create({
            "name": "Phong hanh chinh",
            "company_id": cls.company.id,
        })
        cls.plain_office = cls.env["hr.department"].create({
            "name": "Phong chua bat co",
            "company_id": cls.company.id,
        })
        cls.admin_employee = cls.env["hr.employee"].create({
            "name": "Admin Staff",
            "emp_code": "KV-HOME-ADMIN",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.office.id,
        })
        cls.plain_employee = cls.env["hr.employee"].create({
            "name": "Plain Staff",
            "emp_code": "KV-HOME-PLAIN",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.plain_office.id,
        })
        cls.officer = new_test_user(
            cls.env,
            login="home_dept_officer",
            groups="hr.group_hr_user,hr_attendance.group_hr_attendance_officer",
        )
        cls.officer.tz = "Asia/Ho_Chi_Minh"
        cls.captain = new_test_user(
            cls.env,
            login="home_dept_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.lot

    def _shift(self, employee, department, hours=8, out_department=None):
        start = datetime(2026, 9, 1, 1, 0, 0)
        out_department = out_department or department
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "in_location_id": department.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": start + timedelta(hours=hours),
            "out_department_id": out_department.id,
            "out_location_id": out_department.attendance_location_id.id,
        })
        return attendance

    def _wizard(self, department):
        return self.env["hr.attendance.timesheet.wizard"].with_user(self.officer).create({
            "department_id": department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-01"),
        })

    def _hours(self, department, employee):
        payload = self._wizard(department)._prepare_timesheet()
        total = 0.0
        for key in (
            "official_day", "official_night",
            "mobile_day", "mobile_night",
            "support_day", "support_night",
        ):
            for row in payload[key]:
                if row["employee"].id == employee.id:
                    total += row["total"]
        return total

    def test_unflagged_department_keeps_location_timesheet(self):
        attendance = self._shift(self.admin_employee, self.lot, out_department=self.other_lot)
        self.assertFalse(self.office.timesheet_by_employee_department)
        self.assertEqual(attendance.in_department_id, self.lot)
        self.assertEqual(attendance.out_department_id, self.other_lot)
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.other_lot, self.admin_employee), 0.0)
        self.assertEqual(self._hours(self.office, self.admin_employee), 0.0)

        plain = self._shift(self.plain_employee, self.lot)
        self.assertEqual(plain.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.plain_employee), 8.0)
        self.assertEqual(self._hours(self.plain_office, self.plain_employee), 0.0)

    def test_flagged_department_counts_hours_on_home_timesheet(self):
        self.office.with_user(self.officer).write({
            "timesheet_by_employee_department": True,
        })
        attendance = self._shift(self.admin_employee, self.lot, out_department=self.other_lot)
        self.assertEqual(attendance.in_department_id, self.lot)
        self.assertEqual(attendance.out_department_id, self.other_lot)
        self.assertEqual(attendance.validating_department_id, self.office)
        self.assertEqual(self._hours(self.office, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 0.0)
        self.assertEqual(self._hours(self.other_lot, self.admin_employee), 0.0)

        plain = self._shift(self.plain_employee, self.lot, out_department=self.other_lot)
        self.assertEqual(plain.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.plain_employee), 8.0)
        self.assertEqual(self._hours(self.plain_office, self.plain_employee), 0.0)
        self.assertEqual(self._hours(self.office, self.plain_employee), 0.0)

    def test_enabling_flag_moves_existing_shift_off_the_lot(self):
        attendance = self._shift(self.admin_employee, self.lot)
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 8.0)

        self.office.timesheet_by_employee_department = True
        attendance.invalidate_recordset()
        self.assertEqual(attendance.validating_department_id, self.office)
        self.assertEqual(self._hours(self.office, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 0.0)

        self.office.timesheet_by_employee_department = False
        attendance.invalidate_recordset()
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.office, self.admin_employee), 0.0)

    def test_hr_transfer_still_overrides_home_department_flag(self):
        self.office.timesheet_by_employee_department = True
        attendance = self._shift(self.admin_employee, self.lot, out_department=self.other_lot)
        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.lot,
            "Keep this shift on the parking lot",
        )
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.office, self.admin_employee), 0.0)

    def test_home_and_punch_counts_on_both_sheets(self):
        self.office.with_user(self.officer).write({
            "timesheet_home_and_punch": True,
        })
        attendance = self._shift(self.admin_employee, self.lot, out_department=self.other_lot)
        self.assertFalse(self.office.timesheet_by_employee_department)
        self.assertEqual(attendance.in_department_id, self.lot)
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.office, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.other_lot, self.admin_employee), 0.0)

        plain = self._shift(self.plain_employee, self.lot, out_department=self.other_lot)
        self.assertEqual(plain.validating_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, self.plain_employee), 8.0)
        self.assertEqual(self._hours(self.plain_office, self.plain_employee), 0.0)
        self.assertEqual(self._hours(self.office, self.plain_employee), 0.0)

    def test_home_and_punch_does_not_double_count_same_department(self):
        self.lot.with_user(self.officer).write({"timesheet_home_and_punch": True})
        staff = self.env["hr.employee"].create({
            "name": "Lot Staff",
            "emp_code": "KV-HOME-LOT",
            "pin": "1357",
            "company_id": self.company.id,
            "department_id": self.lot.id,
        })
        attendance = self._shift(staff, self.lot)
        self.assertEqual(attendance.validating_department_id, self.lot)
        self.assertEqual(attendance.in_department_id, self.lot)
        self.assertEqual(self._hours(self.lot, staff), 8.0)
        payload = self._wizard(self.lot)._prepare_timesheet()
        rows = [
            row
            for key in (
                "official_day", "official_night",
                "mobile_day", "mobile_night",
                "support_day", "support_night",
            )
            for row in payload[key]
            if row["employee"].id == staff.id
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["days"], [8])

    def test_home_and_punch_keeps_home_hours_after_hr_transfer(self):
        self.office.timesheet_home_and_punch = True
        attendance = self._shift(self.admin_employee, self.lot, out_department=self.other_lot)
        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.other_lot,
            "Payroll follows checkout",
        )
        self.assertEqual(attendance.validating_department_id, self.other_lot)
        self.assertEqual(self._hours(self.office, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.other_lot, self.admin_employee), 8.0)
        self.assertEqual(self._hours(self.lot, self.admin_employee), 0.0)

    def test_cannot_enable_both_timesheet_flags(self):
        self.office.timesheet_by_employee_department = True
        with self.assertRaises(ValidationError):
            self.office.timesheet_home_and_punch = True

    def test_only_hr_can_set_home_and_punch(self):
        with self.assertRaises(AccessError):
            self.office.with_user(self.captain).write({
                "timesheet_home_and_punch": True,
            })
        self.office.with_user(self.officer).write({
            "timesheet_home_and_punch": True,
        })
        self.assertTrue(self.office.timesheet_home_and_punch)

    def test_only_hr_can_set_the_home_department_flag(self):
        with self.assertRaises(AccessError):
            self.office.with_user(self.captain).write({
                "timesheet_by_employee_department": True,
            })
        self.office.with_user(self.officer).write({
            "timesheet_by_employee_department": True,
        })
        self.assertTrue(self.office.timesheet_by_employee_department)
