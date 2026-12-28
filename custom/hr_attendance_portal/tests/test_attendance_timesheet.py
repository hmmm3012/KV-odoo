# -*- coding: utf-8 -*-

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools.misc import file_path

from .common import AttendancePortalMixin


@tagged("post_install", "-at_install")
class TestAttendanceTimesheet(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.captain = new_test_user(
            cls.env,
            login="timesheet_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.tz = "Asia/Ho_Chi_Minh"
        cls.captain.hr_authorized_department_ids = cls.department
        cls.officer = new_test_user(
            cls.env,
            login="timesheet_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.employee.attendance_manager_id = cls.officer
        cls.support_department = cls.env["hr.department"].create({
            "name": "Support Team",
            "company_id": cls.company.id,
        })
        cls.other_department = cls.env["hr.department"].create({
            "name": "Other Lot",
            "company_id": cls.company.id,
        })
        cls.company.employee_properties_definition = [{
            "name": "test_work_shift",
            "type": "selection",
            "string": "Ca làm việc",
            "selection": [
                ["day", "Ca ngày"],
                ["night", "Ca đêm"],
            ],
        }]
        cls.mobile_tag = cls.env["hr.employee.category"].search([("name", "=", "CĐCĐ")], limit=1)
        if not cls.mobile_tag:
            cls.mobile_tag = cls.env["hr.employee.category"].create({"name": "CĐCĐ"})
        cls.idle = cls.env["hr.employee"].create({
            "name": "An Idle",
            "emp_code": "KV-BCC-IDLE",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.department.id,
        })
        cls.employee.name = "Mai Official"
        cls.night_employee = cls.env["hr.employee"].create({
            "name": "Nam Night",
            "emp_code": "KV-BCC-NIGHT",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.department.id,
            "employee_properties": {"test_work_shift": "night"},
        })
        cls.mobile_employee = cls.env["hr.employee"].create({
            "name": "Cuong Mobile",
            "emp_code": "KV-BCC-MOB",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.department.id,
            "category_ids": [(4, cls.mobile_tag.id)],
        })
        cls.support = cls.env["hr.employee"].create({
            "name": "Binh Support",
            "emp_code": "KV-BCC-SUP",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.support_department.id,
        })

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

    def test_timesheet_splits_official_and_support(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        denied = self._shift(self.employee, day + timedelta(days=1), 6, self.department)
        denied.with_user(self.officer).action_deny_session("absent")
        overtime = self._shift(self.employee, day + timedelta(days=1, hours=6), 10, self.department)
        overtime.with_user(self.officer).action_captain_overtime(2, "peak")
        self._shift(self.support, day, 4, self.department)
        self._shift(self.employee, day + timedelta(hours=8), 8, self.other_department)
        # Night-property staff punched in daytime hours still land in Ca Đêm.
        self._shift(self.night_employee, day + timedelta(hours=8), 8, self.department)
        self._shift(self.mobile_employee, day, 5, self.department)

        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        payload = wizard._prepare_timesheet()
        self.assertEqual([row["name"] for row in payload["official_day"]], ["An Idle", "Mai Official"])
        self.assertEqual([row["name"] for row in payload["official_night"]], ["Nam Night"])
        self.assertEqual([row["name"] for row in payload["mobile_day"]], ["Cuong Mobile"])
        self.assertEqual(payload["mobile_night"], [])
        self.assertEqual([row["name"] for row in payload["support_day"]], ["Binh Support"])
        self.assertEqual(payload["support_night"], [])

        idle, official = payload["official_day"]
        self.assertEqual(idle["worked_days"], 0)
        self.assertEqual(idle["total"], 0)
        self.assertEqual(official["days"], [8, 10])
        self.assertEqual(official["regular"], 16)
        self.assertEqual(official["overtime"], 2)
        self.assertEqual(official["total"], 18)
        self.assertEqual(official["worked_days"], 2)
        self.assertEqual(official["shift"], "Ca Ngày")
        night = payload["official_night"][0]
        self.assertEqual(night["days"], [8, 0])
        self.assertEqual(night["shift"], "Ca Đêm")
        mobile = payload["mobile_day"][0]
        self.assertEqual(mobile["days"], [5, 0])
        self.assertEqual(mobile["total"], 5)
        support = payload["support_day"][0]
        self.assertEqual(support["days"], [4, 0])
        self.assertEqual(support["regular"], 4)
        self.assertEqual(support["worked_days"], 1)
        self.assertEqual(support["support_site"], "Support Team")
        self.assertEqual(support["code"], "KV-BCC-SUP")

        site_totals = wizard._timesheet_site_totals(payload)
        self.assertEqual(site_totals["regular"], 33)
        self.assertEqual(site_totals["overtime"], 2)
        self.assertEqual(site_totals["total"], 35)
        self.assertEqual(site_totals["days"], [25, 10])
        self.assertEqual(site_totals["people_count"], 4)

        preview = wizard._render_preview_html()
        self.assertIn("BẢNG CHẤM CÔNG", preview)
        self.assertIn("Mai Official", preview)
        self.assertIn("Binh Support", preview)
        self.assertIn("Cuong Mobile", preview)
        self.assertIn("Cơ động Ca Ngày", preview)
        self.assertIn("kv-timesheet-scroll", preview)
        self.assertIn("Tổng giờ", preview)
        self.assertNotIn('kv-summary" rowspan="2">Ca</th>', preview)
        self.assertNotIn("Tổng giờ công cả bãi", preview)
        self.assertIn("Tổng cả bãi", preview)
        wizard.action_preview()
        self.assertTrue(wizard.preview_html)

        workbook = load_workbook(BytesIO(wizard._render_xlsx()))
        sheet = workbook.active
        values = [cell.value for row in sheet.iter_rows() for cell in row]
        self.assertIn("T3", values)
        self.assertIn("T4", values)
        self.assertIn("Ca Ngày", values)
        self.assertIn("Ca Đêm", values)
        self.assertIn("Cơ động Ca Ngày", values)
        self.assertIn("Cơ động Ca Đêm", values)
        self.assertIn("Đến hỗ trợ Ca Ngày", values)
        self.assertIn("Đến hỗ trợ Ca Đêm", values)
        self.assertIn("Ghi chú Phụ Cấp", values)
        self.assertIn("Tổng giờ Công", values)
        self.assertFalse(any(isinstance(value, str) and "Tổng giờ công cả bãi" in value for value in values))
        self.assertIn("Tổng cả bãi", values)
        weekday_above_first_day = False
        for row in sheet.iter_rows():
            for cell in row:
                value = cell.value
                if getattr(value, "year", None) == 2026 and value.month == 9 and value.day == 1:
                    self.assertEqual(sheet.cell(cell.row - 1, cell.column).value, "T3")
                    weekday_above_first_day = True
        self.assertTrue(weekday_above_first_day)

    def test_archived_employee_keeps_official_timesheet_row(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        self._shift(self.support, day, 4, self.department)
        archived_idle = self.env["hr.employee"].create({
            "name": "Archived Idle",
            "emp_code": "KV-BCC-ARCH-IDLE",
            "pin": "1357",
            "company_id": self.company.id,
            "department_id": self.department.id,
        })
        for employee in (self.employee, self.support, archived_idle):
            employee.with_context(no_wizard=True).action_archive()
            self.assertFalse(employee.active)

        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        payload = wizard._prepare_timesheet()
        official = next(
            (row for row in payload["official_day"] if row["employee"].id == self.employee.id),
            None,
        )
        self.assertTrue(official)
        self.assertEqual(official["name"], "Mai Official")
        self.assertEqual(official["code"], "KV-PORTAL-001")
        self.assertEqual(official["support_site"], "")
        self.assertEqual(official["days"], [8, 0])
        self.assertNotIn(
            self.employee.id,
            [row["employee"].id for row in payload["support_day"]],
        )
        self.assertNotIn(
            archived_idle.id,
            [row["employee"].id for section in (
                payload["official_day"], payload["official_night"],
                payload["mobile_day"], payload["mobile_night"],
                payload["support_day"], payload["support_night"],
            ) for row in section],
        )
        support = next(
            (row for row in payload["support_day"] if row["employee"].id == self.support.id),
            None,
        )
        self.assertTrue(support)
        self.assertEqual(support["support_site"], "Support Team")

        preview = str(wizard._render_preview_html())
        self.assertIn("Mai Official", preview)
        result = wizard.save_monthly_allowance(
            self.department.id, "2026-09-01", self.employee.id, "co"
        )
        self.assertEqual(result["allowance_type"], "co")

    def test_timesheet_row_order_is_saved_per_lot(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        self._shift(self.idle, day, 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain)
        wizard.save_row_order(self.department.id, [self.employee.id, self.idle.id])

        record = wizard.create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-01"),
        })
        payload = record._prepare_timesheet()
        self.assertEqual(
            [row["name"] for row in payload["official_day"]],
            ["Mai Official", "An Idle"],
        )

        record.action_reset_row_order()
        payload = record._prepare_timesheet()
        self.assertEqual(
            [row["name"] for row in payload["official_day"]],
            ["An Idle", "Mai Official"],
        )
        self.assertFalse(self.env["hr.attendance.timesheet.row.order"].search([
            ("department_id", "=", self.department.id),
        ]))

    def test_merge_mobile_employee_tags(self):
        Category = self.env["hr.employee.category"]
        duplicate = Category.create({"name": "cđcd"})
        ascii_tag = Category.create({"name": "CDCD"})
        other = Category.search([("name", "=", "CĐCT")], limit=1) or Category.create({"name": "CĐCT"})
        holder = self.env["hr.employee"].create({
            "name": "Tag Holder",
            "emp_code": "KV-BCC-TAG",
            "pin": "1357",
            "company_id": self.company.id,
            "department_id": self.department.id,
            "category_ids": [(6, 0, [duplicate.id, ascii_tag.id, other.id])],
        })
        wizard = self.env["hr.attendance.timesheet.wizard"]
        canonical = wizard._merge_mobile_employee_tags()
        self.assertEqual(canonical.name, "CĐCĐ")
        self.assertFalse(duplicate.exists())
        self.assertFalse(ascii_tag.exists())
        self.assertTrue(other.exists())
        self.assertEqual(holder.category_ids, canonical | other)

    def test_support_home_lot_hours_do_not_appear_on_helped_lot(self):
        """One support day must not inherit the helper's other-lot hours."""
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.support, day, 8, self.support_department)
        self._shift(self.support, day + timedelta(days=1), 4, self.department)
        self._shift(self.support, day + timedelta(days=2), 8, self.other_department)

        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-03"),
        })
        payload = wizard._prepare_timesheet()
        self.assertEqual([row["name"] for row in payload["support_day"]], ["Binh Support"])
        support = payload["support_day"][0]
        self.assertEqual(support["days"], [0, 4, 0])
        self.assertEqual(support["total"], 4)
        self.assertEqual(support["worked_days"], 1)

    def test_timesheet_shows_too_short_shift_as_zero_turn(self):
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        day = datetime(2026, 9, 1, 1, 0, 0)
        short = self._shift(self.employee, day, 0.2, self.department)
        self.assertEqual(short.payroll_regular_hours, 0)
        self.assertEqual(short.payroll_overtime_hours, 0)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-01"),
        })
        payload = wizard._prepare_timesheet()
        official = next(row for row in payload["official_day"] if row["name"] == "Mai Official")
        self.assertEqual(official["days"], [0])
        self.assertEqual(official["day_turns"], [(short.id,)])
        preview = str(wizard._render_preview_html())
        self.assertIn('data-attendance-ids="%s"' % short.id, preview)
        self.assertIn("kv-day-zero", preview)
        self.assertIn('title="Có ca 0 giờ — bấm để xem">0</td>', preview)
        cell = wizard.get_hour_cell(self.employee.id, "2026-09-01")
        self.assertEqual([turn["id"] for turn in cell["turns"]], [short.id])
        self.assertEqual(cell["turns"][0]["cell_hours"], "")
        actions = {item["label"]: item for item in cell["turns"][0]["actions"]}
        self.assertEqual(actions["Điều chỉnh giờ công"]["method"], "action_open_correction_wizard")

    def test_timesheet_highlights_half_hour_day_cells(self):
        """Yellow cells still mark .5 values from a captain/HR reduce or legacy data."""
        day = datetime(2026, 9, 1, 1, 0, 0)
        reduced = self._shift(self.employee, day, 8, self.department)
        reduced.with_user(self.officer).action_set_recognized_hours(7.5, "HR rounding display test")
        self._shift(self.employee, day + timedelta(days=1), 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        payload = wizard._prepare_timesheet()
        official = payload["official_day"][-1]
        self.assertEqual(official["days"][0], 7.5)
        self.assertEqual(official["days"][1], 8)
        self.assertTrue(wizard._is_half_hour(7.5))
        self.assertFalse(wizard._is_half_hour(8))
        preview = wizard._render_preview_html()
        self.assertIn("kv-half", preview)
        self.assertIn("Ô vàng = giờ lẻ (.5)", preview)
        self.assertRegex(preview, r'class="kv-day kv-num kv-half[^"]*">7\.5</td>')

    def test_timesheet_rejects_umbrella_parking_group(self):
        parent = self.env["hr.department"].create({
            "name": "All Lots",
            "company_id": self.company.id,
        })
        self.department.parent_id = parent
        self.other_department.parent_id = parent
        self.other_department.attendance_location_id = self.env["hr.attendance.location"].create({
            "name": "Other Lot Gate",
            "company_id": self.company.id,
            "latitude": 10.8,
            "longitude": 106.8,
            "allowed_radius_meters": 100,
            "max_gps_accuracy_meters": 80,
        })
        wizard = self.env["hr.attendance.timesheet.wizard"].create({
            "department_id": parent.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        with self.assertRaises(UserError):
            wizard._prepare_timesheet()

    def test_export_rejects_an_inverted_or_long_range(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-02"),
            "date_to": fields.Date.to_date("2026-09-01"),
        })
        with self.assertRaises(UserError):
            wizard.action_export()
        wizard.date_to = fields.Date.to_date("2026-12-01")
        with self.assertRaises(UserError):
            wizard.action_export()

    def test_hr_exports_multiple_lots_one_sheet_each_in_one_file(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        self._shift(self.support, day, 8, self.support_department)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.officer).create({
            "department_id": self.department.id,
            "department_ids": [(6, 0, [self.department.id, self.support_department.id])],
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        self.assertTrue(wizard.can_export_multi_lot)
        workbook = load_workbook(BytesIO(wizard._render_xlsx()))
        self.assertEqual(workbook.sheetnames, ["Portal Site", "Support Team"])
        portal_values = [
            cell.value for row in workbook["Portal Site"].iter_rows() for cell in row
        ]
        support_values = [
            cell.value for row in workbook["Support Team"].iter_rows() for cell in row
        ]
        self.assertIn("Mai Official", portal_values)
        self.assertIn("Binh Support", support_values)
        self.assertEqual(wizard._filename(), "BCC 01092026-02092026 - Nhieu bai.xlsx")
        action = wizard.action_export()
        self.assertEqual(
            action["url"], "/hr_attendance_portal/timesheet/%s" % wizard.id,
        )

    def test_captain_cannot_export_multiple_lots(self):
        self.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [self.department.id, self.support_department.id])],
        })
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "department_ids": [(6, 0, [self.department.id, self.support_department.id])],
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        self.assertFalse(wizard.can_export_multi_lot)
        with self.assertRaises(AccessError):
            wizard.action_export()
        with self.assertRaises(AccessError):
            wizard._render_xlsx()

    def test_multi_lot_sheet_names_are_unique_and_valid(self):
        Wizard = self.env["hr.attendance.timesheet.wizard"]
        used = set()
        first = Wizard._xlsx_sheet_name(self.department, used)
        second = Wizard._xlsx_sheet_name(self.department, used)
        self.assertEqual(first, "Portal Site")
        self.assertEqual(second, "Portal Site (2)")
        self.assertLessEqual(len(second), 31)

    def test_captain_cannot_export_another_lot(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.other_department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        with self.assertRaises(AccessError):
            wizard.action_export()

    def test_captain_cannot_open_other_lot_timesheet(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.other_department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
        })
        with self.assertRaises(AccessError):
            wizard._prepare_timesheet()

    def test_timesheet_attendances_are_cached_on_the_wizard(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-01"),
        })
        departments = wizard._timesheet_departments()
        department_ids = set(departments.ids)
        location_ids = set(departments.mapped("attendance_location_id").ids)
        first = wizard._timesheet_attendances(department_ids, location_ids)
        second = wizard._timesheet_attendances(department_ids, location_ids)
        self.assertEqual(first, second)
        self.assertIs(first, second)

    def test_hour_cell_links_turns_and_reuses_captain_actions(self):
        """A day cell points at the turns behind it, and panel actions are the existing ones."""
        # This test fixes September dates to check cell layout and action wiring,
        # not the captain's edit window.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        day = datetime(2026, 9, 1, 1, 0, 0)
        morning = self._shift(self.employee, day, 4, self.department)
        afternoon = self._shift(self.employee, day + timedelta(hours=6), 4, self.department)
        # Another lot, another local day: this test checks cell links, and a
        # same-day shift would share the daily standard with the two 4h turns.
        elsewhere = self._shift(self.employee, day + timedelta(days=3), 8, self.other_department)
        overtime = self._shift(self.employee, day + timedelta(days=1), 10, self.department)
        rejected = self._shift(self.employee, day + timedelta(days=4), 10, self.department)
        plain = self._shift(self.employee, day + timedelta(days=5), 8, self.department)
        denied = self._shift(self.employee, day + timedelta(days=2), 6, self.department)
        denied.with_user(self.captain).action_deny_session("absent")

        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-06"),
        })
        payload = wizard._prepare_timesheet()
        official = next(row for row in payload["official_day"] if row["name"] == "Mai Official")
        self.assertEqual(official["day_turns"][0], (morning.id, afternoon.id))
        self.assertEqual(official["days"][0], 8)
        self.assertEqual(official["day_turns"][1], (overtime.id,))
        self.assertEqual(official["day_turns"][2], (denied.id,))
        self.assertIn(denied.id, [attendance_id for turns in official["day_turns"] for attendance_id in turns])
        self.assertNotIn(elsewhere.id, [attendance_id for turns in official["day_turns"] for attendance_id in turns])

        preview = str(wizard._render_preview_html())
        self.assertIn('data-attendance-ids="%s,%s"' % (morning.id, afternoon.id), preview)
        self.assertIn('data-attendance-ids="%s"' % overtime.id, preview)
        self.assertIn("kv-day-empty", preview)
        self.assertIn('data-attendance-ids="%s"' % denied.id, preview)
        self.assertIn("kv-day-zero", preview)
        self.assertIn('title="Có ca 0 giờ — bấm để xem">0</td>', preview)
        denied_cell = wizard.get_hour_cell(self.employee.id, "2026-09-03")
        self.assertEqual([turn["id"] for turn in denied_cell["turns"]], [denied.id])
        self.assertEqual(denied_cell["turns"][0]["session_state"], "denied")
        self.assertEqual(denied_cell["turns"][0]["cell_hours"], "")
        denied_actions = {item["label"]: item for item in denied_cell["turns"][0]["actions"]}
        self.assertEqual(denied_actions["Hoàn tác từ chối"]["method"], "action_open_undo_deny_wizard")

        cell = wizard.get_hour_cell(self.employee.id, "2026-09-01")
        self.assertEqual(wizard.date_from, fields.Date.to_date("2026-09-01"))
        self.assertEqual(wizard.date_to, fields.Date.to_date("2026-09-06"))
        self.assertEqual(wizard.department_id, self.department)
        self.assertEqual([turn["id"] for turn in cell["turns"]], [morning.id, afternoon.id])
        self.assertEqual(cell["employee_name"], "Mai Official")
        self.assertEqual(cell["turns"][0]["check_in"], "01/09/2026 08:00")
        self.assertEqual(cell["turns"][0]["check_out"], "01/09/2026 12:00")
        form_action = wizard.hour_cell_form_action(morning.id)
        captain_form = self.env.ref("hr_attendance_portal.view_hr_attendance_form_captain")
        self.assertEqual(form_action["res_model"], "hr.attendance")
        self.assertEqual(form_action["res_id"], morning.id)
        self.assertEqual(form_action["views"], [[captain_form.id, "form"]])
        self.assertEqual(form_action["target"], "new")
        self.assertFalse(form_action["context"]["edit"])
        self.assertTrue(form_action["context"]["kv_timesheet_shift"])
        with self.assertRaises(UserError):
            wizard.hour_cell_form_action(elsewhere.id)

        idle = wizard.get_hour_cell(self.idle.id, "2026-09-01")
        self.assertEqual(idle["turns"], [])
        with self.assertRaises(UserError):
            wizard.get_hour_cell(self.employee.id, "2026-08-01")
        with self.assertRaises(UserError):
            wizard.get_hour_cell(999999, "2026-09-01")

        overtime_cell = wizard.get_hour_cell(self.employee.id, "2026-09-02")
        actions = {item["label"]: item for item in overtime_cell["turns"][0]["actions"]}
        self.assertEqual(actions["Duyệt làm thêm"]["method"], "action_open_overtime_wizard")
        self.assertFalse(actions["Duyệt làm thêm"].get("rejected"))
        self.assertEqual(actions["Từ chối làm thêm"]["method"], "action_open_overtime_wizard")
        self.assertTrue(actions["Từ chối làm thêm"]["rejected"])
        self.assertEqual(actions["Điều chỉnh giờ công"]["method"], "action_open_correction_wizard")
        self.assertEqual(actions["Từ chối ca"]["method"], "action_deny_session")
        self.assertNotIn("Chốt ca", actions)
        model = type(self.env["hr.attendance"])
        for item in overtime_cell["turns"][0]["actions"]:
            self.assertTrue(callable(getattr(model, item["method"])))

        officer = new_test_user(
            self.env,
            login="timesheet_hour_officer",
            groups="hr_attendance.group_hr_attendance_officer",
        )
        self.employee.attendance_manager_id = officer
        officer_cell = wizard.with_user(officer).get_hour_cell(self.employee.id, "2026-09-02")
        officer_methods = [item["method"] for item in officer_cell["turns"][0]["actions"]]
        self.assertIn("action_close_session", officer_methods)
        with self.assertRaises(AccessError):
            getattr(overtime.with_user(self.captain), "action_close_session")()

        other = new_test_user(
            self.env,
            login="timesheet_hour_other",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        other.hr_authorized_department_ids = self.other_department
        with self.assertRaises(AccessError):
            wizard.with_user(other).get_hour_cell(self.employee.id, "2026-09-01")
        with self.assertRaises(AccessError):
            getattr(overtime.with_user(other), "action_open_overtime_wizard")()

        overtime_view = self.env.ref("hr_attendance_portal.view_hr_attendance_overtime_wizard_form")
        self.assertIn('name="rejected"', overtime_view.arch)
        opened = getattr(overtime.with_user(self.captain), actions["Duyệt làm thêm"]["method"])()
        self.assertEqual(opened["res_model"], "hr.attendance.overtime.wizard")
        self.assertEqual(opened["views"], [[False, "form"]])
        decision = self.env[opened["res_model"]].with_user(self.captain).with_context(
            **opened["context"]
        ).create({"reason": "peak"})
        self.assertFalse(decision.rejected)
        decision.action_apply()
        self.assertEqual(overtime.overtime_state, "captain_reviewed")

        reject_cell = wizard.get_hour_cell(self.employee.id, "2026-09-05")
        reject_action = next(
            item for item in reject_cell["turns"][0]["actions"] if item["label"] == "Từ chối làm thêm"
        )
        opened = getattr(rejected.with_user(self.captain), reject_action["method"])()
        self.assertEqual(opened["res_model"], "hr.attendance.overtime.wizard")
        decision = self.env[opened["res_model"]].with_user(self.captain).with_context(
            **opened["context"], default_rejected=True
        ).create({"reason": "không tính"})
        self.assertTrue(decision.rejected)
        decision.action_apply()
        self.assertTrue(rejected.overtime_case_ids.decision_ids.filtered(
            lambda item: item.decision_type == "captain_reject"
        ))

        plain_cell = wizard.get_hour_cell(self.employee.id, "2026-09-06")
        plain_actions = {item["label"]: item for item in plain_cell["turns"][0]["actions"]}
        opened = getattr(
            plain.with_user(self.captain), plain_actions["Điều chỉnh giờ công"]["method"]
        )()
        self.assertEqual(opened["res_model"], "hr.attendance.correction.wizard")
        self.assertEqual(opened["views"], [[False, "form"]])
        self.assertEqual(opened["context"]["default_attendance_id"], plain.id)
        self.assertIn("default_proposed_check_in", opened["context"])
        self.assertIn("default_proposed_check_out", opened["context"])
        self.assertIn("default_adjustment_mode", opened["context"])
        self.assertIn("default_recognized_hours", opened["context"])
        self.assertIn("default_can_set_recognized_hours", opened["context"])
        getattr(plain.with_user(self.captain), plain_actions["Từ chối ca"]["method"])("vắng")
        self.assertEqual(plain.session_state, "denied")

    def test_correction_wizard_action_includes_views_and_context(self):
        """The client maps action.views. call_kw does not add that key."""
        attendance = self._shift(
            self.employee,
            fields.Datetime.now() - timedelta(days=1, hours=8),
            8,
            self.department,
        )
        action = attendance.with_user(self.captain).action_open_correction_wizard()
        self.assertEqual(action["type"], "ir.actions.act_window")
        self.assertEqual(action["res_model"], "hr.attendance.correction.wizard")
        self.assertEqual(action["view_mode"], "form")
        self.assertEqual(action["target"], "new")
        self.assertEqual(action["views"], [[False, "form"]])
        context = action["context"]
        self.assertEqual(context["default_attendance_id"], attendance.id)
        self.assertEqual(context["default_adjustment_mode"], "punch")
        self.assertTrue(context["default_proposed_check_in"])
        self.assertTrue(context["default_proposed_check_out"])
        self.assertIn("default_recognized_hours", context)
        self.assertIn("default_elapsed_hours", context)
        self.assertIn("default_can_set_recognized_hours", context)

    def test_overtime_wizard_action_includes_views(self):
        """The client maps action.views. call_kw does not add that key."""
        attendance = self._shift(
            self.employee,
            fields.Datetime.now() - timedelta(days=1, hours=10),
            10,
            self.department,
        )
        opened = attendance.with_user(self.captain).action_open_overtime_wizard()
        self.assertEqual(opened["type"], "ir.actions.act_window")
        self.assertEqual(opened["res_model"], "hr.attendance.overtime.wizard")
        self.assertEqual(opened["view_mode"], "form")
        self.assertEqual(opened["target"], "new")
        self.assertEqual(opened["views"], [[False, "form"]])
        self.assertEqual(opened["context"]["default_attendance_id"], attendance.id)

    def test_timesheet_form_has_no_preview_button(self):
        view = self.env.ref("hr_attendance_portal.view_hr_attendance_timesheet_wizard_form")
        self.assertNotIn("Xem bảng công", view.arch)
        self.assertNotIn('name="action_preview"', view.arch)
        wizard = self.env["hr.attendance.timesheet.wizard"].new({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-06"),
        })
        wizard._onchange_timesheet_filters()
        self.assertIn("kv-timesheet", wizard.preview_html or "")

    def test_timesheet_shift_buttons_stay_with_the_panel(self):
        """Action buttons on the timesheet shift dialog are stacked, not replacements."""
        source = Path(
            file_path("hr_attendance_portal/static/src/timesheet_shift_stack.js")
        ).read_text(encoding="utf-8")
        manifest = Path(file_path("hr_attendance_portal/__manifest__.py")).read_text(encoding="utf-8")
        preview = Path(
            file_path("hr_attendance_portal/static/src/timesheet_preview_field.js")
        ).read_text(encoding="utf-8")
        self.assertIn("timesheet_shift_stack.js", manifest)
        self.assertIn("kv-timesheet-shift-root", source)
        self.assertIn("reloadOpenShiftForm", source)
        self.assertIn("root.load()", source)
        self.assertIn("reloadOpenShiftForm()", preview)
        self.assertIn("dockTimesheetShiftDialog({ asRoot: true })", preview)
        for name in (
            "action_open_correction_wizard",
            "action_open_overtime_wizard",
            "action_deny_session",
            "action_open_undo_deny_wizard",
            "action_open_hr_overtime_wizard",
            "action_open_transfer_validating_wizard",
            "action_open_restore_wizard",
            "action_close_session",
            "action_reopen_session",
        ):
            self.assertIn('"%s"' % name, source)

    def test_timesheet_monthly_allowance_column_and_excel(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-30"),
        })
        result = wizard.save_monthly_allowance(
            self.department.id, "2026-09-15", self.employee.id, "co"
        )
        self.assertEqual(result["allowance_type"], "co")
        self.assertEqual(result["month"], "2026-09-01")
        stored = self.env["hr.attendance.monthly.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("month", "=", "2026-09-01"),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "co")

        payload = wizard._prepare_timesheet()
        self.assertEqual(payload["monthly_allowance_month"], fields.Date.to_date("2026-09-01"))
        official = next(
            row for row in payload["official_day"] if row["employee"].id == self.employee.id
        )
        self.assertEqual(official["monthly_allowance"], "co")
        self.assertEqual(official["monthly_allowance_label"], "PC CO")

        preview = str(wizard._render_preview_html())
        self.assertIn(">Phụ cấp</th>", preview)
        self.assertIn("kv-timesheet-monthly-allowance", preview)
        self.assertIn('data-month="2026-09-01"', preview)
        self.assertRegex(preview, r'<option value="co" selected="selected">PC CO</option>')
        self.assertIn("kv-allowance-cell has-allowance", preview)

        workbook = load_workbook(BytesIO(wizard._render_xlsx()))
        values = [cell.value for row in workbook.active.iter_rows() for cell in row]
        self.assertIn("PC CO", values)

    def test_timesheet_monthly_allowance_cross_month_is_readonly(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-25"),
            "date_to": fields.Date.to_date("2026-10-05"),
        })
        payload = wizard._prepare_timesheet()
        self.assertFalse(payload["monthly_allowance_month"])
        preview = str(wizard._render_preview_html())
        self.assertIn(">Phụ cấp</th>", preview)
        self.assertNotIn("kv-timesheet-monthly-allowance", preview)
        self.assertIn("Chọn khoảng ngày trong một tháng", preview)

