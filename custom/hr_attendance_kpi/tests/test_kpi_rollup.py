# -*- coding: utf-8 -*-

from datetime import timedelta
from unittest.mock import patch

from dateutil.relativedelta import relativedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo import fields
from odoo.fields import Date
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestHrAttendanceKpi(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "KPI Test Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "company_id": cls.env.company.id,
        })
        cls.department = cls.env["hr.department"].create({
            "name": "KPI Site",
            "company_id": cls.env.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "KPI Worker",
            "emp_code": "KV-KPI-001",
            "department_id": cls.department.id,
        })
        cls.month = Date.today().replace(day=1)
        cls.criterion_uniform = cls.env.ref("hr_attendance_kpi.kpi_criterion_uniform")
        cls.criterion_late = cls.env.ref("hr_attendance_kpi.kpi_criterion_late")
        cls.criterion_safety = cls.env.ref("hr_attendance_kpi.kpi_criterion_safety")

        cls.captain = new_test_user(
            cls.env,
            login="kpi_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.department.id])],
        })
        cls.hr_user = new_test_user(
            cls.env,
            login="kpi_hr",
            groups="hr.group_hr_user",
        )

        cls.sheet = cls.env["hr.kpi.monthly.sheet"].create({
            "department_id": cls.department.id,
            "month_date": cls.month,
        })
        cls.line = cls.sheet.employee_ids.filtered(lambda l: l.employee_id == cls.employee)
        assert cls.line, "Expected employee line on KPI sheet"

    def setUp(self):
        super().setUp()
        self.addCleanup(self.env.registry.clear_cache)

    def _daily_fail(self, day, criterion, note=False, deduction_percent=False):
        Daily = self.env["hr.kpi.daily.line"]
        vals = {"is_fail": True, "note": note}
        if criterion.group_code in ("A", "B"):
            vals["deduction_percent"] = (
                deduction_percent if deduction_percent is not False else criterion._deduction_for_hits(1)
            )
        line = Daily.search([
            ("monthly_employee_id", "=", self.line.id),
            ("date", "=", day),
            ("criterion_id", "=", criterion.id),
        ], limit=1)
        if not line:
            line = Daily.create({
                "monthly_employee_id": self.line.id,
                "date": day,
                "criterion_id": criterion.id,
                **vals,
            })
        else:
            line.write(vals)
        return line

    def test_tiered_uniform_three_hits_caps_at_twenty(self):
        for offset in range(3):
            self._daily_fail(self.month + relativedelta(days=offset), self.criterion_uniform)
        self.line.action_recompute()
        self.assertEqual(self.line.group_c_percent, 20.0)
        self.assertEqual(self.line.kpi_remaining_percent, 80.0)

    def test_manual_ab_and_rollup_total_capped(self):
        self.line.write({"manual_a_percent": 15, "manual_b_percent": 10})
        self._daily_fail(self.month, self.criterion_late)
        self.line.action_recompute()
        self.assertEqual(self.line.group_d_percent, 20.0)
        self.assertEqual(self.line.total_deduction_percent, 45.0)

    def test_hr_lock_blocks_captain_edits(self):
        self.sheet.with_user(self.hr_user).action_hr_lock()
        with self.assertRaises(UserError):
            self.line.with_user(self.captain).write({"manual_a_percent": 5})

    def test_deadline_blocks_captain_after_lock_day(self):
        self.env.company.kpi_lock_day = 1
        past_month = (Date.today() - relativedelta(months=2)).replace(day=1)
        old_sheet = self.env["hr.kpi.monthly.sheet"].create({
            "department_id": self.department.id,
            "month_date": past_month,
        })
        emp_line = old_sheet.employee_ids[0]
        with self.assertRaises(UserError):
            emp_line.with_user(self.captain).write({"manual_b_percent": 5})

    def test_wizard_syncs_month_grid(self):
        wizard = self.env["hr.kpi.daily.wizard"].create({
            "department_id": self.department.id,
            "month_date": self.month,
            "employee_id": self.employee.id,
        })
        wizard.action_open_daily_grid()
        count = self.env["hr.kpi.daily.line"].search_count([
            ("monthly_employee_id", "=", self.line.id),
        ])
        days_in_month = (self.month + relativedelta(months=1, days=-1)).day
        criteria_count = self.env["hr.kpi.criterion"].search_count(
            self.env["hr.kpi.criterion"]._daily_criteria_domain()
        )
        self.assertEqual(count, days_in_month * criteria_count)

    def test_export_xlsx_sets_binary(self):
        self.line.write({"manual_a_percent": 5, "manual_a_note": "Test case"})
        self.sheet.action_export_xlsx()
        self.assertTrue(self.sheet.export_file)
        self.assertTrue(self.sheet.export_file_name.endswith(".xlsx"))

    def test_captain_cannot_hr_lock(self):
        with self.assertRaises(AccessError):
            self.sheet.with_user(self.captain).action_hr_lock()

    def test_hub_onchange_day_lines_without_saved_hub(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).new({
            "month_date": self.month,
        })
        hub.department_id = self.department
        hub._onchange_filters()
        days_in_month = (self.month + relativedelta(months=1, days=-1)).day
        self.assertEqual(len(hub.day_line_ids), days_in_month)
        self.assertTrue(all(line.hub_id == hub for line in hub.day_line_ids))

    def test_hub_day_sync(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        self.assertTrue(hub.sheet_id)
        days_in_month = (self.month + relativedelta(months=1, days=-1)).day
        self.assertEqual(len(hub.day_line_ids), days_in_month)
        day_line = hub.day_line_ids.filtered(lambda l: l.date == self.month)
        action = day_line.action_open_day()
        self.assertEqual(action["res_model"], "hr.kpi.daily.line")
        self.assertIn(("is_fail", "=", True), action["domain"])
        count = self.env["hr.kpi.daily.line"].search_count(action["domain"])
        self.assertEqual(count, 0)

    def test_hub_open_day_without_manual_save(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).new({
            "month_date": self.month,
        })
        hub.department_id = self.department
        hub._onchange_filters()
        # Odoo 19 exists() returns new records as existing by convention.
        self.assertFalse(hub._origin)
        day_line = hub.day_line_ids.filtered(lambda line: line.date == self.month)
        self.assertEqual(len(day_line), 1)
        action = day_line.action_open_day()
        self.assertEqual(action["res_model"], "hr.kpi.daily.line")
        persisted = self.env["hr.kpi.hub"].search(
            [
                ("department_id", "=", self.department.id),
                ("month_date", "=", self.month),
            ],
            order="id desc",
            limit=1,
        )
        self.assertTrue(persisted)
        self.assertTrue(persisted.sheet_id)
        count = self.env["hr.kpi.daily.line"].search_count(action["domain"])
        self.assertEqual(count, 0)

    def test_inline_daily_line_create(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        Daily = self.env["hr.kpi.daily.line"].with_user(self.captain)
        line = Daily.with_context(
            kpi_sheet_id=hub.sheet_id.id,
            kpi_hub_date=fields.Date.to_string(self.month),
        ).create({
            "employee_id": self.employee.id,
            "date": self.month,
            "criterion_id": self.criterion_uniform.id,
            "note": "Inline entry",
        })
        self.assertTrue(line.is_fail)
        self.assertEqual(line.note, "Inline entry")
        self.assertEqual(line.employee_id, self.employee)

    def test_daily_entry_wizard_creates_fail_line(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        entry = self.env["hr.kpi.daily.entry"].create({
            "sheet_id": hub.sheet_id.id,
            "date": self.month,
            "employee_id": self.employee.id,
            "criterion_id": self.criterion_uniform.id,
            "note": "Không mặc đồng phục",
        })
        entry.action_save()
        line = self.env["hr.kpi.daily.line"].search([
            ("sheet_id", "=", hub.sheet_id.id),
            ("date", "=", self.month),
            ("employee_id", "=", self.employee.id),
            ("criterion_id", "=", self.criterion_uniform.id),
        ], limit=1)
        self.assertTrue(line.is_fail)
        self.assertEqual(line.note, "Không mặc đồng phục")
        self.assertGreater(self.line.group_c_percent, 0)

    def test_action_open_kpi_hub_creates_record(self):
        action = self.env["hr.kpi.hub"].with_user(self.captain).action_open_kpi_hub()
        hub = self.env["hr.kpi.hub"].browse(action["res_id"])
        self.assertTrue(hub.exists())
        self.assertTrue(hub.month_date)

    def test_hr_and_multi_lot_captain_can_open_kpi_hub(self):
        second = self.env["hr.department"].create({
            "name": "KPI Site 2",
            "company_id": self.env.company.id,
        })
        action = self.env["hr.kpi.hub"].with_user(self.hr_user).action_open_kpi_hub()
        hub = self.env["hr.kpi.hub"].browse(action["res_id"])
        self.assertTrue(hub.exists())
        self.assertTrue(hub.department_id)
        self.assertTrue(hub.month_date)

        self.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, (self.department | second).ids)],
        })
        action = self.env["hr.kpi.hub"].with_user(self.captain).action_open_kpi_hub()
        hub = self.env["hr.kpi.hub"].browse(action["res_id"])
        self.assertTrue(hub.exists())
        self.assertIn(hub.department_id, self.department | second)

    def test_captain_sees_kpi_menu(self):
        Menu = self.env["ir.ui.menu"].with_user(self.captain)
        kpi_menu = self.env.ref("hr_attendance_kpi.menu_hr_kpi_hub")
        visible = Menu._visible_menu_ids()
        self.assertIn(kpi_menu.id, visible)

    def test_hub_captain_readonly_after_lock_deadline(self):
        hub = self.env["hr.kpi.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        self.assertTrue(hub.lock_deadline)
        past_day = hub.lock_deadline + timedelta(days=1)
        with patch.object(fields.Date, "context_today", return_value=past_day):
            hub.invalidate_recordset(["captain_readonly", "lock_deadline_passed"])
            hub._compute_captain_edit_flags()
        self.assertTrue(hub.lock_deadline_passed)
        self.assertTrue(hub.captain_readonly)

    def test_hub_hr_still_edits_before_lock_after_deadline(self):
        hub = self.env["hr.kpi.hub"].with_user(self.hr_user).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        past_day = hub.lock_deadline + timedelta(days=1)
        with patch.object(fields.Date, "context_today", return_value=past_day):
            hub.invalidate_recordset(["captain_readonly", "lock_deadline_passed"])
            hub._compute_captain_edit_flags()
        self.assertTrue(hub.lock_deadline_passed)
        self.assertFalse(hub.captain_readonly)

    def test_captain_hub_syncs_department_members(self):
        """Site captain opening KPI must not read hr.employee.version_id (Odoo 19)."""
        Sheet = self.env["hr.kpi.monthly.sheet"].sudo()
        Sheet.search([
            ("department_id", "=", self.department.id),
            ("month_date", "=", self.month),
        ]).unlink()
        hub = self.env["hr.kpi.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        self.assertTrue(hub.sheet_id)
        hub.sheet_id.with_user(self.captain)._ensure_employee_lines()
        self.assertEqual(
            hub.sheet_id.employee_ids.mapped("employee_id"),
            self.department.sudo().member_ids,
        )

    def test_deduction_for_hits_tiered_below_threshold(self):
        self.assertEqual(self.criterion_uniform._deduction_for_hits(2), 10.0)
        self.assertEqual(self.criterion_late._deduction_for_hits(1), 20.0)

    def test_ab_criteria_in_daily_domain(self):
        domain = self.env["hr.kpi.criterion"]._daily_criteria_domain()
        codes = set(
            self.env["hr.kpi.criterion"].search(domain).mapped("code")
        )
        self.assertIn("A_SAFETY", codes)
        self.assertIn("B_SKILL", codes)
        self.assertEqual(len(codes), 6)

    def test_daily_safety_rollup_group_a(self):
        self._daily_fail(self.month, self.criterion_safety)
        self.line.action_recompute()
        self.assertEqual(self.line.group_a_percent, 20.0)

    def test_daily_fail_auto_recomputes_without_manual_action(self):
        self.assertEqual(self.line.group_c_percent, 0.0)
        self._daily_fail(self.month, self.criterion_uniform)
        self.line.invalidate_recordset()
        self.assertEqual(self.line.group_c_percent, 5.0)

    def test_manual_ab_write_auto_recomputes_total(self):
        self._daily_fail(self.month, self.criterion_late)
        self.line.write({"manual_a_percent": 10})
        self.line.invalidate_recordset()
        self.assertEqual(self.line.group_d_percent, 20.0)
        self.assertEqual(self.line.total_deduction_percent, 30.0)

    def test_legacy_submitted_normalized_when_hub_opens_sheet(self):
        self.sheet.write({"state": "submitted"})
        hub = self.env["hr.kpi.hub"].create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        self.assertEqual(hub.sheet_id.state, "draft")

    def test_hr_lock_from_draft_without_captain_submit(self):
        self._daily_fail(self.month, self.criterion_uniform)
        self.line.invalidate_recordset()
        self.assertGreater(self.line.group_c_percent, 0)
        self.sheet.with_user(self.hr_user).action_hr_lock()
        self.assertEqual(self.sheet.state, "locked")

    def test_captain_unlink_daily_fail_line(self):
        daily_line = self._daily_fail(self.month, self.criterion_uniform, note="sẽ xóa")
        self.line.invalidate_recordset()
        self.assertGreater(self.line.group_c_percent, 0)
        daily_line.with_user(self.captain).unlink()
        self.line.invalidate_recordset()
        self.assertEqual(self.line.group_c_percent, 0.0)
        self.assertFalse(daily_line.exists())

    def test_unlink_blocked_when_sheet_locked(self):
        line = self._daily_fail(self.month, self.criterion_uniform)
        self.sheet.with_user(self.hr_user).action_hr_lock()
        with self.assertRaises(UserError):
            line.with_user(self.captain).unlink()

    def test_day_list_action_readonly_for_captain_when_locked(self):
        self._daily_fail(self.month, self.criterion_uniform)
        self.sheet.with_user(self.hr_user).action_hr_lock()
        self.sheet.invalidate_recordset()
        Entry = self.env["hr.kpi.daily.entry"].with_user(self.captain)
        action = Entry._day_list_action(self.sheet, self.month)
        self.assertTrue(action["context"]["kpi_captain_readonly"])
        self.assertEqual(
            action["views"][0][0],
            self.env.ref("hr_attendance_kpi.view_hr_kpi_daily_day_entries_list_readonly").id,
        )

    def test_day_list_action_editable_for_hr_when_locked(self):
        self.sheet.with_user(self.hr_user).action_hr_lock()
        action = self.env["hr.kpi.daily.entry"].with_user(self.hr_user)._day_list_action(
            self.sheet, self.month
        )
        self.assertFalse(action["context"]["kpi_captain_readonly"])
        self.assertEqual(
            action["views"][0][0],
            self.env.ref("hr_attendance_kpi.view_hr_kpi_daily_day_entries_list").id,
        )

    def test_month_rollup_detail_action_lists_fails(self):
        self._daily_fail(self.month, self.criterion_uniform, note="ghi chú rollup")
        self._daily_fail(
            self.month + relativedelta(days=1),
            self.criterion_late,
            note="đi trễ",
        )
        action = self.line.action_open_month_deduction_detail()
        self.assertEqual(action["res_model"], "hr.kpi.monthly.employee")
        self.assertEqual(action["res_id"], self.line.id)
        fail_lines = self.env["hr.kpi.daily.line"].search([
            ("monthly_employee_id", "=", self.line.id),
            ("is_fail", "=", True),
        ])
        self.assertEqual(len(fail_lines), 2)

    def test_hub_monthly_domain_hides_zero_deduction(self):
        other_emp = self.env["hr.employee"].create({
            "name": "No KPI worker",
            "emp_code": "KV-KPI-002",
            "department_id": self.department.id,
        })
        self.sheet._ensure_employee_lines()
        other_line = self.sheet.employee_ids.filtered(lambda l: l.employee_id == other_emp)
        self.assertTrue(other_line)
        self._daily_fail(self.month, self.criterion_uniform)
        self.line.action_recompute()
        self.assertGreater(self.line.total_deduction_percent, 0)
        self.assertTrue(self.line.has_deduction)
        self.assertEqual(other_line.total_deduction_percent, 0.0)
        self.assertFalse(other_line.has_deduction)
        visible = self.sheet.employee_ids.filtered("has_deduction")
        self.assertEqual(visible.mapped("employee_id"), self.employee)

    def test_hub_sheet_deduction_employees_subset(self):
        other_emp = self.env["hr.employee"].create({
            "name": "Clean roster worker",
            "emp_code": "KV-KPI-003",
            "department_id": self.department.id,
        })
        self.sheet._ensure_employee_lines()
        self._daily_fail(self.month, self.criterion_uniform)
        self.line.action_recompute()
        hub = self.env["hr.kpi.hub"].create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        hub._update_sheet()
        self.assertGreater(len(hub.sheet_employee_ids), 1)
        self.assertEqual(
            hub.sheet_deduction_employee_ids.mapped("employee_id"),
            self.employee,
        )

    def test_rollup_ab_single_column_combines_manual_and_daily(self):
        self.line.write({"manual_a_percent": 5, "manual_b_percent": 3})
        self._daily_fail(self.month, self.criterion_safety)
        self.line.action_recompute()
        self.assertEqual(self.line.group_a_percent, 20.0)
        self.line.invalidate_recordset()
        self.assertEqual(self.line.rollup_a_percent, 25.0)
        self.assertEqual(self.line.rollup_b_percent, 3.0)
        # rollup = manual + daily (20), so an override must stay at or above 20.
        self.line.write({"rollup_a_percent": 30.0})
        self.assertEqual(self.line.manual_a_percent, 10.0)
        self.assertEqual(self.line.rollup_a_percent, 30.0)

    def test_hub_monthly_list_view_one_column_per_group(self):
        arch = self.env.ref("hr_attendance_kpi.view_hr_kpi_hub_form").arch
        self.assertNotIn("A % tay", arch)
        self.assertNotIn("B % tay", arch)
        self.assertIn('name="rollup_a_percent"', arch)
        self.assertIn('name="rollup_b_percent"', arch)
        self.assertIn("sheet_deduction_employee_ids", arch)

    def test_day_entry_list_views_avoid_undefined_group_code_exprs(self):
        """List modifiers must not reference group_code per-row (Owl EvalError when unset)."""
        for xmlid in (
            "hr_attendance_kpi.view_hr_kpi_daily_day_entries_list",
            "hr_attendance_kpi.view_hr_kpi_daily_day_entries_list_readonly",
        ):
            arch = self.env.ref(xmlid).arch
            self.assertNotIn('invisible="group_code', arch)
            self.assertNotIn('required="group_code', arch)

    def test_day_entry_list_has_row_delete_widget(self):
        view = self.env.ref("hr_attendance_kpi.view_hr_kpi_daily_day_entries_list")
        self.assertIn('widget="kpi_row_delete"', view.arch)
        self.assertIn('name="delete_button"', view.arch)
        readonly_view = self.env.ref(
            "hr_attendance_kpi.view_hr_kpi_daily_day_entries_list_readonly"
        )
        self.assertNotIn('widget="kpi_row_delete"', readonly_view.arch)
        line = self._daily_fail(self.month, self.criterion_uniform)
        self.assertIn("delete_button", line._fields)
        self.assertEqual(line.delete_button, "")

    def test_daily_ab_requires_deduction_percent(self):
        Daily = self.env["hr.kpi.daily.line"]
        with self.assertRaises(ValidationError):
            Daily.create({
                "monthly_employee_id": self.line.id,
                "date": self.month,
                "criterion_id": self.criterion_safety.id,
                "is_fail": True,
            })
        with self.assertRaises(ValidationError):
            Daily.create({
                "monthly_employee_id": self.line.id,
                "date": self.month + relativedelta(days=1),
                "criterion_id": self.env.ref("hr_attendance_kpi.kpi_criterion_skill").id,
                "is_fail": True,
                "deduction_percent": 0,
            })
        ok = Daily.create({
            "monthly_employee_id": self.line.id,
            "date": self.month + relativedelta(days=2),
            "criterion_id": self.criterion_safety.id,
            "is_fail": True,
            "deduction_percent": 25,
        })
        self.assertEqual(ok.deduction_percent, 25)

    def test_daily_ab_rollup_sums_line_percents(self):
        skill = self.env.ref("hr_attendance_kpi.kpi_criterion_skill")
        self._daily_fail(self.month, self.criterion_safety, deduction_percent=20)
        self._daily_fail(self.month + relativedelta(days=1), skill, deduction_percent=10)
        self._daily_fail(self.month + relativedelta(days=2), self.criterion_safety, deduction_percent=30)
        self.line.action_recompute()
        self.assertEqual(self.line.group_a_percent, 50.0)
        self.assertEqual(self.line.group_b_percent, 10.0)

    def test_daily_uniform_line_has_no_required_deduction(self):
        line = self._daily_fail(self.month, self.criterion_uniform)
        self.assertFalse(line.deduction_percent)