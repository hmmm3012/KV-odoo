# -*- coding: utf-8 -*-

from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import AttendancePortalMixin


@tagged("post_install", "-at_install")
class TestDailyAllowance(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.captain = new_test_user(
            cls.env,
            login="allowance_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.tz = "Asia/Ho_Chi_Minh"
        cls.other_captain = new_test_user(
            cls.env,
            login="allowance_other_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.srcs = cls.env["hr.department"].create({
            "name": "SRCS",
            "company_id": cls.company.id,
        })
        cls.sgp = cls.env["hr.department"].create({
            "name": "Sài Gòn Pearl",
            "company_id": cls.company.id,
        })
        cls.other = cls.env["hr.department"].create({
            "name": "Other Lot",
            "company_id": cls.company.id,
        })
        cls.captain.hr_authorized_department_ids = cls.department | cls.srcs | cls.sgp
        cls.other_captain.hr_authorized_department_ids = cls.other
        cls.employee.name = "Mai Official"
        cls.idle = cls.env["hr.employee"].create({
            "name": "An Idle",
            "emp_code": "KV-PC-IDLE",
            "pin": "1357",
            "company_id": cls.company.id,
            "department_id": cls.department.id,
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

    def _wizard(self, department, day="2026-09-01"):
        return self.env["hr.attendance.timesheet.wizard"].create({
            "department_id": department.id,
            "date_from": fields.Date.to_date("2026-09-01"),
            "date_to": fields.Date.to_date("2026-09-02"),
            "allowance_month": fields.Date.to_date("2026-09-01"),
            "allowance_date": fields.Date.to_date(day),
        })

    def _save(self, department, employee, allowance_type, day="2026-09-01", user=None):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        if user:
            wizard = wizard.with_user(user)
        return wizard.save_daily_allowances(
            department.id,
            day,
            [{"employee_id": employee.id, "allowance_type": allowance_type}],
            "2026-09-01",
            "2026-09-02",
        )

    def test_allowance_given_name_uses_last_two_tokens(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        self.assertEqual(wizard._allowance_given_name("Nguyễn Văn A"), "Văn A")
        self.assertEqual(wizard._allowance_given_name("Mai Official"), "Mai Official")
        self.assertEqual(wizard._allowance_given_name("Solo"), "Solo")

    def test_archived_employee_keeps_daily_allowance(self):
        self._shift(self.employee, datetime(2026, 9, 1, 1, 0, 0), 8, self.department)
        self.employee.with_context(no_wizard=True).action_archive()
        self.assertFalse(self.employee.active)
        self._save(self.department, self.employee, "co", user=self.captain)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("date", "=", fields.Date.to_date("2026-09-01")),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "co")
        grid = str(self._wizard(self.department)._render_allowance_grid_html())
        self.assertIn("Mai Official", grid)
        self.assertNotIn("không có ca làm việc", grid)

    def test_summary_matrix_and_rollup(self):
        self._save(self.department, self.employee, "co", user=self.captain)
        wizard = self._wizard(self.department)
        summary = str(wizard._render_allowance_summary_html())
        self.assertIn("kv-allowance-matrix", summary)
        self.assertIn("Theo nhân viên", summary)
        self.assertIn("kv-allowance-rollup-table", summary)
        self.assertNotIn("Ma trận tháng", summary)
        self.assertIn("Mai Official", summary)
        self.assertIn("PC CO: 1 ngày", summary)

    def test_allowance_month_spans_full_calendar_month(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].create({
            "department_id": self.department.id,
            "date_from": fields.Date.to_date("2026-09-15"),
            "date_to": fields.Date.to_date("2026-09-16"),
            "allowance_month": fields.Date.to_date("2026-09-01"),
            "allowance_date": fields.Date.to_date("2026-09-01"),
        })
        period_from, period_to = wizard._allowance_period()
        self.assertEqual(period_from, fields.Date.to_date("2026-09-01"))
        self.assertEqual(period_to, fields.Date.to_date("2026-09-30"))
        summary = str(wizard._render_allowance_summary_html())
        self.assertEqual(summary.count("kv-allowance-matrix-day"), 30)

    def test_workplace_codes_match_short_name_and_full_name(self):
        Allowance = self.env["hr.attendance.daily.allowance"]
        self.assertEqual(Allowance._workplace_codes(self.department), set())
        self.assertEqual(Allowance._workplace_codes(self.srcs), {"SRCS"})
        self.assertEqual(Allowance._workplace_codes(self.sgp), {"SGP"})
        sunrise = self.env["hr.department"].create({
            "name": "Sunrise City South",
            "company_id": self.company.id,
        })
        self.assertIn("SRCS", Allowance._workplace_codes(sunrise))
        self.assertNotIn("sidewalk", Allowance._allowed_type_keys(self.srcs))
        self.assertIn("gate_both", Allowance._allowed_type_keys(self.srcs))
        self.assertIn("sidewalk", Allowance._allowed_type_keys(self.sgp))
        self.assertNotIn("gate_both", Allowance._allowed_type_keys(self.sgp))

    def test_day_grid_saved_only_until_search_or_save(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 4, self.department)
        self._shift(self.employee, day + timedelta(hours=5), 3, self.department)
        denied = self._shift(self.idle, day, 6, self.department)
        denied.action_deny_session("absent")

        wizard = self._wizard(self.department)
        html = str(wizard._render_allowance_grid_html())
        self.assertNotIn("Một phụ cấp cho mỗi người trong ngày", html)
        self.assertNotIn('data-employee-id="%s"' % self.employee.id, html)
        self.assertNotIn("Mai Official", html)
        self.assertNotIn("An Idle", html)
        self.assertIn("Chưa có nhân viên", html)

        payload = self._save(self.department, self.employee, "co", user=self.captain)
        self.assertIsInstance(payload, dict)
        self.assertIn("summary_html", payload)
        self.assertIn("grid_html", payload)
        summary = payload["summary_html"]
        self.assertIn("kv-allowance-matrix", summary)
        self.assertIn("Mai Official", summary)
        self.assertIn("PC CO: 1 ngày", summary)
        grid = payload["grid_html"]
        self.assertEqual(grid.count('data-employee-id="%s"' % self.employee.id), 1)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("date", "=", "2026-09-01"),
        ])
        self.assertEqual(stored.allowance_type, "co")
        self.assertEqual(len(stored), 1)

        self._save(self.department, self.employee, "gate_out", user=self.captain)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("date", "=", "2026-09-01"),
        ])
        self.assertEqual(stored.allowance_type, "gate_out")

        self._save(self.department, self.employee, False, user=self.captain)
        self.assertFalse(self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("date", "=", "2026-09-01"),
        ]))

    def test_site_only_types_and_people_without_hours(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.srcs)
        with self.assertRaises(UserError):
            self._save(self.srcs, self.employee, "sidewalk")
        self._save(self.srcs, self.employee, "gate_both")
        self.assertEqual(
            self.env["hr.attendance.daily.allowance"].search([
                ("department_id", "=", self.srcs.id),
            ]).allowance_type,
            "gate_both",
        )

        self._shift(self.employee, day + timedelta(days=1), 8, self.sgp)
        with self.assertRaises(UserError):
            self._save(self.sgp, self.employee, "gate_both", day="2026-09-02")
        payload = self._save(self.sgp, self.employee, "sidewalk", day="2026-09-02")
        summary = payload["summary_html"]
        self.assertIn("PC vỉa hè", summary)
        self.assertIn('title="02/09/2026"', summary)

        payload = self._save(self.department, self.idle, "co")
        self.assertIn("An Idle", payload["summary_html"])

    def test_other_captain_cannot_save(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.department)
        with self.assertRaises(AccessError):
            self._save(self.department, self.employee, "co", user=self.other_captain)

    def test_new_allowance_roster_without_hours_saves_stale_grid(self):
        """Roster employee with no payroll hours that day can receive a new allowance."""
        payload = self._save(self.department, self.idle, "co", user=self.captain)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.idle.id),
            ("department_id", "=", self.department.id),
            ("date", "=", "2026-09-01"),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "co")
        self.assertIn("An Idle", payload["grid_html"])
        self.assertIn("không có ca làm việc", payload["grid_html"])

    def test_allowance_employees_without_hours(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        day = datetime(2026, 9, 2, 1, 0, 0)
        self._shift(self.employee, day, 4, self.department)
        stale = wizard.allowance_employees_without_hours(
            self.department.id,
            "2026-09-02",
            [self.employee.id, self.idle.id],
        )
        self.assertEqual(stale, [self.idle.id])

    def test_stale_allowance_can_be_cleared(self):
        self.env["hr.attendance.daily.allowance"].create({
            "employee_id": self.idle.id,
            "department_id": self.department.id,
            "date": "2026-09-01",
            "allowance_type": "co",
        })
        html = str(self._wizard(self.department)._render_allowance_grid_html())
        self.assertIn("An Idle", html)
        self.assertIn("không có ca làm việc", html)
        self._save(self.department, self.idle, "gate_in", user=self.captain)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.idle.id),
        ])
        self.assertEqual(stored.allowance_type, "gate_in")
        self._save(self.department, self.idle, False)
        self.assertFalse(self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.idle.id),
        ]))

    def test_search_allowance_employees_filters_by_lot(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        hits = wizard.search_allowance_employees(self.department.id, "Idle")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], self.idle.id)
        self.assertFalse(wizard.search_allowance_employees(self.other.id, "Idle"))

    def test_defaults_apply_and_only_empty(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        day = "2026-09-01"
        wizard.save_allowance_defaults(self.department.id, [
            {"allowance_type": "co", "employee_id": self.employee.id},
            {"allowance_type": "gate_out", "employee_id": self.idle.id},
        ])
        grid = self._wizard(self.department, day)
        html = str(grid._render_allowance_grid_html())
        self.assertNotIn("Mai Official", html)
        self.assertNotIn("An Idle", html)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 0)

        preview = wizard.apply_daily_allowance_defaults(
            self.department.id, day, "2026-09-01", "2026-09-30", True
        )
        self.assertIn("Mai Official", preview)
        self.assertIn("An Idle", preview)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 0)

        self._save(self.department, self.employee, "gate_in", day=day)
        preview = wizard.apply_daily_allowance_defaults(
            self.department.id, day, "2026-09-01", "2026-09-30", True
        )
        self.assertIn('value="gate_in"', preview)
        self.assertNotIn('value="co" selected', preview)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("date", "=", day),
        ])
        self.assertEqual(stored.allowance_type, "gate_in")

    def test_multiple_defaults_per_type(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        extra = self.env["hr.employee"].create({
            "name": "Hai Backup",
            "emp_code": "KV-PC-BAK",
            "pin": "2468",
            "company_id": self.company.id,
            "department_id": self.department.id,
        })
        wizard.save_allowance_defaults(self.department.id, [
            {"allowance_type": "co", "employee_id": self.employee.id},
            {"allowance_type": "co", "employee_id": extra.id},
            {"allowance_type": "gate_out", "employee_id": self.idle.id},
        ])
        config = wizard.get_allowance_default_config(self.department.id)
        allowed = self.env["hr.attendance.daily.allowance"]._allowed_type_keys(
            self.department
        )
        self.assertEqual(len(config), len(allowed))
        for line in config:
            self.assertGreaterEqual(len(line["employees"]), 1)
        co = next(line for line in config if line["allowance_type"] == "co")
        self.assertEqual(len(co["employees"]), 2)
        self.assertEqual(
            set(emp["employee_id"] for emp in co["employees"]),
            {self.employee.id, extra.id},
        )
        day = "2026-09-03"
        grid = self._wizard(self.department, day)
        grid._render_allowance_grid_html()
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 0)
        preview = wizard.apply_daily_allowance_defaults(
            self.department.id, day, "2026-09-01", "2026-09-30", True
        )
        self.assertEqual(preview.count('<tr class="kv-allowance-row"'), 3)

    def test_partial_day_still_applies_remaining_defaults(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        day = "2026-09-05"
        wizard.save_allowance_defaults(self.department.id, [
            {"allowance_type": "co", "employee_id": self.employee.id},
            {"allowance_type": "gate_out", "employee_id": self.idle.id},
        ])
        self.env["hr.attendance.daily.allowance"].create({
            "employee_id": self.employee.id,
            "department_id": self.department.id,
            "date": day,
            "allowance_type": "co",
        })
        grid = self._wizard(self.department, day)
        grid._render_allowance_grid_html()
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 1)
        preview = wizard.apply_daily_allowance_defaults(
            self.department.id, day, "2026-09-01", "2026-09-30", True
        )
        self.assertIn("An Idle", preview)
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 1)

    def test_save_dedupes_duplicate_employee_lines(self):
        day = "2026-09-04"
        shift_start = datetime(2026, 9, 4, 1, 0, 0)
        self._shift(self.employee, shift_start, 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"]
        wizard.with_user(self.captain).save_daily_allowances(
            self.department.id,
            day,
            [
                {"employee_id": self.employee.id, "allowance_type": "co"},
                {"employee_id": self.employee.id, "allowance_type": "gate_out"},
            ],
            "2026-09-01",
            "2026-09-30",
        )
        stored = self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("date", "=", day),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "gate_out")

    def test_save_refresh_grid_matches_work_date_month(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        day = "2026-10-15"
        self._shift(
            self.employee,
            datetime(2026, 10, 15, 1, 0, 0),
            8,
            self.department,
        )
        payload = wizard.with_user(self.captain).save_daily_allowances(
            self.department.id,
            day,
            [{"employee_id": self.employee.id, "allowance_type": "co"}],
            "2026-09-01",
            "2026-09-30",
        )
        self.assertIn("kv-allowance-grid", payload["grid_html"])
        self.assertIn('data-date="2026-10-15"', payload["grid_html"])

    def test_save_refresh_grid_omits_empty_rows(self):
        wizard = self.env["hr.attendance.timesheet.wizard"]
        day = "2026-09-07"
        payload = wizard.with_user(self.captain).save_daily_allowances(
            self.department.id,
            day,
            [
                {"employee_id": self.employee.id, "allowance_type": "co"},
                {"employee_id": self.idle.id, "allowance_type": False},
            ],
            "2026-09-01",
            "2026-09-30",
        )
        grid = payload["grid_html"]
        self.assertIn("Mai Official", grid)
        self.assertNotIn("An Idle", grid)

    def test_allowance_grid_includes_row_remove_control(self):
        day = "2026-09-08"
        self._save(self.department, self.employee, "co", day=day)
        html = str(self._wizard(self.department, day)._render_allowance_grid_html())
        self.assertIn("kv-allowance-row-remove", html)
        self.assertIn(
            'data-persisted="1"',
            html,
            msg="Saved rows must be marked so remove + Lưu can unlink them.",
        )

        wizard = self.env["hr.attendance.timesheet.wizard"]
        wizard.save_allowance_defaults(self.department.id, [
            {"allowance_type": "co", "employee_id": self.idle.id},
        ])
        preview = wizard.apply_daily_allowance_defaults(
            self.department.id, day, "2026-09-01", "2026-09-30", True
        )
        self.assertIn("kv-allowance-row-remove", preview)
        idle_row = next(
            part
            for part in preview.split("<tr ")
            if 'data-employee-id="%s"' % self.idle.id in part
        )
        self.assertNotIn('data-persisted="1"', idle_row)

    def test_save_removed_persisted_allowance_via_clear_line(self):
        """Matches client remove on a saved row: absent from visible rows, explicit clear."""
        day = "2026-09-09"
        self._save(self.department, self.employee, "co", day=day)
        self._save(self.department, self.idle, "gate_out", day=day)
        wizard = self.env["hr.attendance.timesheet.wizard"]
        wizard.with_user(self.captain).save_daily_allowances(
            self.department.id,
            day,
            [{"employee_id": self.idle.id, "allowance_type": False}],
            "2026-09-01",
            "2026-09-30",
        )
        self.assertEqual(
            self.env["hr.attendance.daily.allowance"].search_count([
                ("department_id", "=", self.department.id),
                ("date", "=", day),
            ]),
            1,
        )
        self.assertTrue(self.env["hr.attendance.daily.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("date", "=", day),
        ]))

    def test_onchange_allowance_date_refreshes_day_grid(self):
        """Changing Ngày on Phụ cấp must rebuild allowance_grid_html (client uses it via useEffect)."""
        wizard = self._wizard(self.department, day="2026-09-01")
        self._save(self.department, self.employee, "co", day="2026-09-01")
        html_day_one = str(wizard._render_allowance_grid_html())
        self.assertIn('data-date="2026-09-01"', html_day_one)
        wizard.allowance_date = fields.Date.to_date("2026-09-02")
        wizard._onchange_allowance_date()
        html_day_two = str(wizard.allowance_grid_html)
        self.assertIn("kv-allowance-grid", html_day_two)
        self.assertIn('data-date="2026-09-02"', html_day_two)
        self.assertNotEqual(html_day_one, html_day_two)

    def test_search_finds_support_punch_at_lot(self):
        support = self.env["hr.employee"].create({
            "name": "Visitor Punch",
            "emp_code": "KV-VIS",
            "pin": "8642",
            "company_id": self.company.id,
            "department_id": self.other.id,
        })
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(support, day, 8, self.department)
        wizard = self.env["hr.attendance.timesheet.wizard"]
        hits = wizard.search_allowance_employees(self.department.id, "Visitor")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], support.id)

    def test_monthly_allowance_save_update_and_clear(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain)
        result = wizard.save_monthly_allowance(
            self.department.id, "2026-09-18", self.employee.id, "co"
        )
        self.assertEqual(result["allowance_type"], "co")
        self.assertEqual(result["label"], "PC CO")
        self.assertEqual(result["month"], "2026-09-01")
        stored = self.env["hr.attendance.monthly.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("department_id", "=", self.department.id),
            ("month", "=", "2026-09-01"),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "co")

        wizard.save_monthly_allowance(
            self.department.id, "2026-09-01", self.employee.id, "gate_out"
        )
        stored = self.env["hr.attendance.monthly.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("month", "=", "2026-09-01"),
        ])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored.allowance_type, "gate_out")

        cleared = wizard.save_monthly_allowance(
            self.department.id, "2026-09-01", self.employee.id, False
        )
        self.assertFalse(cleared["allowance_type"])
        self.assertFalse(self.env["hr.attendance.monthly.allowance"].search([
            ("employee_id", "=", self.employee.id),
            ("month", "=", "2026-09-01"),
        ]))

    def test_monthly_allowance_site_rules_and_permissions(self):
        day = datetime(2026, 9, 1, 1, 0, 0)
        self._shift(self.employee, day, 8, self.srcs)
        self._shift(self.employee, day + timedelta(days=1), 8, self.sgp)
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain)
        with self.assertRaises(UserError):
            wizard.save_monthly_allowance(
                self.srcs.id, "2026-09-01", self.employee.id, "sidewalk"
            )
        wizard.save_monthly_allowance(
            self.srcs.id, "2026-09-01", self.employee.id, "gate_both"
        )
        with self.assertRaises(UserError):
            wizard.save_monthly_allowance(
                self.sgp.id, "2026-09-01", self.employee.id, "gate_both"
            )
        with self.assertRaises(AccessError):
            wizard.with_user(self.other_captain).save_monthly_allowance(
                self.department.id, "2026-09-01", self.idle.id, "co"
            )
        with self.assertRaises(UserError):
            self.env["hr.attendance.timesheet.wizard"].save_monthly_allowance(
                self.other.id, "2026-09-01", self.idle.id, "co"
            )

    def test_monthly_allowance_summary_tab_sync(self):
        wizard = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain)
        wizard.save_monthly_allowance(
            self.department.id, "2026-09-01", self.employee.id, "co"
        )
        record = self._wizard(self.department)
        summary = str(record._render_allowance_summary_html())
        self.assertIn("Phụ cấp tháng 09/2026", summary)
        self.assertIn("kv-allowance-monthly-table", summary)
        self.assertIn("PC CO", summary)
        rendered = wizard.render_allowance_summary(
            self.department.id, "2026-09-01", "2026-09-30"
        )
        self.assertIn("Mai Official", rendered)
        self.assertIn("Phụ cấp tháng 09/2026", rendered)
