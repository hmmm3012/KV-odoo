# -*- coding: utf-8 -*-

import base64
from datetime import datetime, timedelta
from io import BytesIO

from openpyxl import load_workbook

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@tagged("post_install", "-at_install")
class TestAttendanceBridgeTimesheetExport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Export Lot Gate",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.other_location = cls.env["hr.attendance.location"].create({
            "name": "Other Export Lot Gate",
            "latitude": 10.83,
            "longitude": 106.63,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.yard = cls.env["hr.department"].create({
            "name": "Export Lot",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.other_yard = cls.env["hr.department"].create({
            "name": "Other Export Lot",
            "company_id": cls.company.id,
            "attendance_location_id": cls.other_location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Export Employee",
            "emp_code": "KV-EXP-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.other_employee = cls.env["hr.employee"].create({
            "name": "Other Export Employee",
            "emp_code": "KV-EXP-002",
            "company_id": cls.company.id,
            "department_id": cls.other_yard.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="timesheet_export_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.tz = "Asia/Ho_Chi_Minh"
        cls.captain.hr_authorized_department_ids = cls.yard
        cls.officer = new_test_user(
            cls.env,
            login="timesheet_export_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )

    def _shift(self, employee, start, hours, department):
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "in_location_id": department.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": start + timedelta(hours=hours),
        })
        return attendance

    def _bridge(self, user=None):
        return self.env["hr.attendance.bridge"].with_user(user or self.captain)

    def _workbook(self, content):
        return load_workbook(BytesIO(content), data_only=False)

    def _sheet_values(self, workbook):
        sheet = workbook[workbook.sheetnames[0]]
        return sheet.title, [list(row) for row in sheet.iter_rows(values_only=True)]

    def test_export_matches_button_workbook_and_filename(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.yard)
        self._shift(self.employee, day + timedelta(days=1), 10, self.yard)
        args = {
            "yard": "Export Lot",
            "date_from": "2026-09-01",
            "date_to": "2026-09-02",
        }
        payload = self._bridge().export_timesheet(args)
        file_data = payload["file"]
        self.assertEqual(file_data["mime_type"], XLSX_MIME)
        content = base64.b64decode(file_data["content_base64"])
        self.assertEqual(file_data["size"], len(content))
        self.assertGreater(len(content), 1000)

        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(
            self.captain
        ).with_context(lang=self.captain.lang).create({
            "department_id": self.yard.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        self.assertEqual(file_data["file_name"], wizard._filename())
        button_content = wizard._render_xlsx()
        button_sheet, button_rows = self._sheet_values(self._workbook(button_content))
        bridge_sheet, bridge_rows = self._sheet_values(self._workbook(content))
        self.assertEqual(bridge_sheet, button_sheet)
        self.assertEqual(bridge_rows, button_rows)
        self.assertEqual(bridge_sheet, "Export Lot")
        flat = [value for row in bridge_rows for value in row if value is not None]
        self.assertIn("HỌ VÀ TÊN", flat)
        self.assertIn("Tổng cả bãi", flat)
        self.assertIn("Export Employee", flat)
        self.assertIn("KV-EXP-001", flat)
        # The 10-hour shift counts 8 until its overtime is approved: 8 + 8 = 16.
        person = next(row for row in bridge_rows if "KV-EXP-001" in row)
        numbers = person[person.index("KV-EXP-001") + 1:]
        self.assertEqual([value for value in numbers if value is not None][:3], [8, 8, 16])
        self.assertEqual(payload["timesheet"]["yard"], "Export Lot")
        self.assertEqual(payload["timesheet"]["date_from"], "2026-09-01")
        self.assertEqual(len(payload["timesheet"]["blocks"]), 6)

    def test_export_uses_the_language_of_the_user(self):
        self.env["res.lang"]._activate_lang("vi_VN")
        self.captain.lang = "vi_VN"
        payload = self._bridge().with_context(lang="en_US").export_timesheet({
            "yard": "Export Lot",
            "date_from": "2026-09-01",
            "date_to": "2026-09-02",
        })
        content = base64.b64decode(payload["file"]["content_base64"])
        _sheet, rows = self._sheet_values(self._workbook(content))
        self.assertIn("( Từ Ngày 01/09/2026 đến 02/09/2026 )", rows[1])

    def test_export_full_month_uses_button_month_filename(self):
        payload = self._bridge().export_timesheet({
            "yard": "Export Lot",
            "date_from": "2026-09-01",
            "date_to": "2026-09-30",
        })
        self.assertEqual(payload["file"]["file_name"], "BCC T9.2026 Export Lot.xlsx")

    def test_captain_cannot_export_another_lot(self):
        with self.assertRaises(BridgeHttpError) as caught:
            self._bridge().export_timesheet({
                "yard": "Other Export Lot",
                "date_from": "2026-09-01",
                "date_to": "2026-09-02",
            })
        self.assertEqual(caught.exception.status, 403)

    def test_export_rejects_inverted_or_too_long_range(self):
        with self.assertRaises(BridgeHttpError) as inverted:
            self._bridge().export_timesheet({
                "yard": "Export Lot",
                "date_from": "2026-09-02",
                "date_to": "2026-09-01",
            })
        self.assertEqual(inverted.exception.status, 400)
        with self.assertRaises(BridgeHttpError) as too_long:
            self._bridge().export_timesheet({
                "yard": "Export Lot",
                "date_from": "2026-09-01",
                "date_to": "2026-12-01",
            })
        self.assertEqual(too_long.exception.status, 400)

    def test_officer_can_export_any_lot(self):
        payload = self._bridge(self.officer).export_timesheet({
            "yard": "Other Export Lot",
            "date_from": "2026-09-01",
            "date_to": "2026-09-02",
        })
        self.assertEqual(payload["file"]["file_name"], "BCC 01092026-02092026 Other Export Lot.xlsx")
