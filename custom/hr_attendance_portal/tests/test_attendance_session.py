# -*- coding: utf-8 -*-

from datetime import datetime, timedelta

import pytz
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import AttendancePortalMixin

PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")


@tagged("post_install", "-at_install")
class TestAttendanceSession(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.company.attendance_missing_checkout_hours = 12.0
        cls.captain = new_test_user(
            cls.env,
            login="session_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.department
        cls.officer = new_test_user(
            cls.env,
            login="session_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.employee.attendance_manager_id = cls.officer

    def _session(self, hours, check_out=True):
        # Each helper call gets its own day; overlapping shifts for the same
        # employee are rejected by hr.attendance._check_validity.
        seq = getattr(self, "_session_seq", 0)
        self._session_seq = seq + 1
        end = fields.Datetime.now() - timedelta(days=seq)
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
        })
        if check_out:
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
        return attendance

    def _session_days_ago(self, days, hours=11):
        if days:
            local_end = (datetime.now(PORTAL_TZ) - timedelta(days=days)).replace(
                hour=10, minute=0, second=0, microsecond=0,
            )
            end = local_end.astimezone(pytz.UTC).replace(tzinfo=None)
        else:
            end = fields.Datetime.now()
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
        })
        attendance.with_context(attendance_original_punch=True).write({"check_out": end})
        return attendance

    def test_worked_time_rounds_to_payroll_hours(self):
        Attendance = self.env["hr.attendance"]
        end = fields.Datetime.now().replace(microsecond=0)
        cases = (
            (timedelta(), 0),
            (timedelta(hours=1, minutes=24), 1.0),
            (timedelta(hours=1, minutes=25), 1.5),
            (timedelta(hours=1, minutes=30), 1.5),
            (timedelta(hours=1, minutes=31), 1.5),
            (timedelta(hours=1, minutes=44), 1.5),
            (timedelta(hours=1, minutes=45), 2.0),
            (timedelta(hours=1, minutes=49), 2.0),
            (timedelta(hours=1, minutes=59), 2.0),
            (timedelta(hours=4, minutes=31), 4.5),
            (timedelta(hours=1, minutes=50), 2.0),
            (timedelta(hours=1, minutes=52), 2.0),
            (timedelta(hours=2, minutes=20), 2.0),
            (timedelta(hours=2, minutes=28), 2.5),
            (timedelta(hours=2, minutes=40), 2.5),
            (timedelta(hours=2, minutes=45), 3.0),
            (timedelta(hours=2, minutes=55), 3.0),
            (timedelta(hours=7, minutes=27), 7.5),
            (timedelta(hours=9, minutes=15), 9.0),
            (timedelta(hours=12, minutes=24), 12.0),
            (timedelta(hours=12, minutes=30), 12.5),
            (timedelta(hours=12, minutes=44), 12.5),
            (timedelta(hours=12, minutes=49), 13.0),
            (timedelta(hours=12, minutes=50), 13.0),
            (timedelta(hours=12), 12.0),
        )
        for delta, expected in cases:
            rounded = Attendance._round_elapsed_hours(end - delta, end)
            self.assertAlmostEqual(rounded, expected, places=4, msg=str(delta))
            self.assertAlmostEqual(
                Attendance._round_worked_hours(delta.total_seconds() / 3600.0),
                expected,
                places=4,
                msg=str(delta),
            )

        under = self._session(7 + 44 / 60)
        self.assertAlmostEqual(under.raw_elapsed_hours, 7 + 44 / 60, places=2)
        self.assertAlmostEqual(under.recognized_regular_hours, 7.5, places=4)
        self.assertAlmostEqual(under.payroll_regular_hours, 7.5, places=4)
        self.assertEqual(under.overtime_candidate_hours, 0)

        over_end = under.check_in - timedelta(minutes=1)
        over = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": over_end - timedelta(hours=8, minutes=15),
        })
        over.with_context(attendance_original_punch=True).write({"check_out": over_end})
        self.assertEqual(over.session_state, "validated")
        self.assertAlmostEqual(over.recognized_regular_hours, 8, places=4)
        self.assertAlmostEqual(over.overtime_candidate_hours, 0.0, places=4)

    def _closed_slice(self, end, minutes):
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": end - timedelta(minutes=minutes),
        })
        attendance.with_context(attendance_original_punch=True).write({"check_out": end})
        return attendance

    def _on_domain(self, attendance, domain):
        return bool(self.env["hr.attendance"].search([("id", "=", attendance.id)] + domain))

    def test_closed_session_leaves_captain_queue(self):
        """Đã chốt counts as handled: a closed shift leaves Ca cần xử lý.

        Missing checkout is kept in exception_code when HR closes the shift,
        so the queue must exclude closed itself. Reopening puts the shift
        back for the captain.
        """
        action = self.env.ref("hr_attendance_portal.action_site_captain_session")
        domain = safe_eval(action.domain)
        attendance = self._session(15)
        self.assertEqual(attendance.session_state, "pending_review")
        self.assertEqual(attendance.exception_code, "missing_checkout")
        self.assertTrue(self._on_domain(attendance, domain))

        attendance.with_user(self.officer).action_close_session()
        self.assertEqual(attendance.session_state, "closed")
        self.assertFalse(self._on_domain(attendance, domain))

        attendance.with_user(self.officer).action_reopen_session()
        self.assertEqual(attendance.session_state, "pending_review")
        self.assertTrue(self._on_domain(attendance, domain))

    def test_shift_under_twenty_five_minutes_hidden_by_default_filter(self):
        """Short closed shifts stay off Lượt hợp lệ until the captain clears the filter."""
        action = self.env.ref("hr_attendance_portal.action_site_captain_attendance")
        action_domain = safe_eval(action.domain)
        context = safe_eval(action.context)
        self.assertEqual(context.get("search_default_hide_under_25_minutes"), 1)
        arch = etree.fromstring(action.search_view_id.arch)
        filt = arch.xpath("//filter[@name='hide_under_25_minutes']")
        self.assertEqual(len(filt), 1)
        self.assertEqual(filt[0].get("string"), "Hide Shifts Under 25 Minutes")
        hidden = action_domain + safe_eval(filt[0].get("domain"))

        self.assertEqual(len(arch.xpath("//filter[@name='pending_review']")), 1)
        session = self.env.ref("hr_attendance_portal.action_site_captain_session")
        self.assertNotIn("search_default_hide_under_25_minutes", safe_eval(session.context))

        short = self._session(14 / 60.0)
        self.assertTrue(short.check_in and short.check_out)
        self.assertEqual(short.session_state, "validated")
        self.assertEqual(short.recognized_regular_hours, 0)
        self.assertEqual(short.payroll_regular_hours, 0)
        self.assertTrue(self._on_domain(short, action_domain))
        self.assertFalse(self._on_domain(short, hidden))

        counted = self._closed_slice(short.check_in - timedelta(minutes=1), 15)
        self.assertAlmostEqual(counted.recognized_regular_hours, 0.0, places=4)
        self.assertTrue(self._on_domain(counted, action_domain))
        self.assertFalse(self._on_domain(counted, hidden))

        just_under = self._closed_slice(counted.check_in - timedelta(minutes=1), 24)
        self.assertEqual(just_under.recognized_regular_hours, 0)
        self.assertTrue(self._on_domain(just_under, action_domain))
        self.assertFalse(self._on_domain(just_under, hidden))

        boundary = self._closed_slice(just_under.check_in - timedelta(minutes=1), 25)
        self.assertAlmostEqual(boundary.recognized_regular_hours, 0.5, places=4)
        self.assertTrue(self._on_domain(boundary, hidden))

        # Remainder under 25 minutes, but the shift itself is longer than 25.
        hour_block = self._closed_slice(boundary.check_in - timedelta(minutes=1), 84)
        self.assertAlmostEqual(hour_block.recognized_regular_hours, 1.0, places=4)
        self.assertTrue(self._on_domain(hour_block, hidden))

        # Must stay open: a 20-hour closed slice would overlap the short
        # sessions already created in this test, and missing_checkout only
        # applies when there is no check-out.
        forgotten = self._session(20, check_out=False)
        self.assertEqual(forgotten.exception_code, "missing_checkout")
        self.assertEqual(forgotten.recognized_regular_hours, 0)
        self.assertTrue(self._on_domain(forgotten, hidden))

        if "vi_VN" in dict(self.env["res.lang"].get_installed()):
            self.env["ir.ui.menu"]._sync_edge_case_vietnamese_labels()
            translated = etree.fromstring(
                action.search_view_id.with_context(lang="vi_VN").arch
            )
            label = translated.xpath("//filter[@name='hide_under_25_minutes']")[0].get("string")
            self.assertEqual(label, "Ẩn ca dưới 25 phút")

    def test_short_session_is_validated(self):
        attendance = self._session(6)
        self.assertEqual(attendance.session_state, "validated")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6, places=2)
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        self.assertEqual(attendance.overtime_state, "not_required")

    def test_long_session_waits_for_captain_and_hr(self):
        attendance = self._session(11)
        self.assertEqual(attendance.session_state, "pending_review")
        self.assertEqual(attendance.exception_code, "excessive_duration")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.overtime_candidate_hours, 3, places=2)
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        self.assertEqual(attendance.overtime_state, "pending_captain")

    def test_duration_above_overtime_cap_is_missing_checkout(self):
        attendance = self._session(15)
        self.assertEqual(attendance.session_state, "pending_review")
        self.assertEqual(attendance.exception_code, "missing_checkout")
        self.assertEqual(attendance.recognized_regular_hours, 0)
        self.assertEqual(attendance.overtime_candidate_hours, 0)
        self.assertEqual(attendance.overtime_state, "not_required")

    def test_recognized_hours_auto_checkout_on_missing_checkout(self):
        now = fields.Datetime.now()
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": now - timedelta(hours=20),
        })
        self.assertEqual(attendance.exception_code, "missing_checkout")
        self.assertFalse(attendance.check_out)
        action = attendance.with_user(self.captain).action_open_correction_wizard()
        self.assertTrue(action["context"]["default_can_set_recognized_hours"])
        self.assertEqual(action["context"]["default_adjustment_mode"], "punch")
        context = dict(action["context"])
        context["default_adjustment_mode"] = "recognized"
        wizard = self.env["hr.attendance.correction.wizard"].with_user(self.captain).with_context(
            **context
        ).create({
            "reason": "forgot checkout, worked eight",
            "recognized_hours": 8.0,
        })
        self.assertTrue(wizard.can_set_recognized_hours)
        self.assertEqual(wizard.adjustment_mode, "recognized")
        wizard.action_apply()
        self.assertTrue(attendance.check_out)
        self.assertLessEqual(attendance.check_out, fields.Datetime.now())
        self.assertEqual(attendance.exception_code, "none")
        self.assertEqual(attendance.session_state, "validated")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8.0, places=2)
        self.assertEqual(attendance.overtime_state, "not_required")
        self.assertEqual(attendance.work_status, "finished")
        self.assertEqual(attendance.employee_id.attendance_state, "checked_out")

    def test_reduce_regular_alias_still_sets_recognized_hours(self):
        attendance = self._session(8)
        attendance.with_user(self.captain).action_reduce_regular(
            6.0, "legacy alias"
        )
        self.assertAlmostEqual(attendance.payroll_regular_hours, 6.0, places=4)
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6.0, places=4)
        self.assertEqual(attendance.session_state, "validated")

    def test_reduce_regular_auto_checkout_caps_at_now(self):
        now = fields.Datetime.now()
        check_in = now - timedelta(hours=2)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": check_in,
        })
        attendance.with_user(self.captain).action_set_recognized_hours(8.0, "still on site")
        self.assertLessEqual(attendance.check_out, fields.Datetime.now())
        self.assertGreater(attendance.check_out, check_in)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8.0, places=2)
        self.assertEqual(attendance.session_state, "validated")

    def test_captain_reduces_several_forgotten_checkout_shifts_at_once(self):
        # Fixture days are older than the captain window; window tests are separate.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        now = fields.Datetime.now()

        def shift(hours, end):
            attendance = self.env["hr.attendance"].create({
                "employee_id": self.employee.id,
                "check_in": end - timedelta(hours=hours),
            })
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
            return attendance

        first = shift(20, now - timedelta(days=3))
        second = shift(22, now - timedelta(days=2))
        open_shift = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": now - timedelta(hours=20),
        })
        self.assertEqual(first.exception_code, "missing_checkout")
        self.assertEqual(second.exception_code, "missing_checkout")
        with self.assertRaises(UserError):
            open_shift.with_user(self.captain).action_open_bulk_reduce_wizard()
        action = (first | second | open_shift).with_user(self.captain).action_open_bulk_reduce_wizard()
        wizard = self.env["hr.attendance.reduce.bulk.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({"reason": "forgot checkout", "hours": 12})
        self.assertEqual(wizard.shift_count, 2)
        wizard.action_apply()
        self.assertEqual(first.session_state, "validated")
        self.assertEqual(second.session_state, "validated")
        self.assertAlmostEqual(first.recognized_regular_hours, 8, places=2)
        self.assertAlmostEqual(second.recognized_regular_hours, 8, places=2)
        self.assertAlmostEqual(first.overtime_candidate_hours, 4, places=2)
        self.assertEqual(first.overtime_state, "captain_reviewed")
        self.assertEqual(open_shift.check_out, False)

    def test_captain_can_increase_recognized_above_elapsed(self):
        attendance = self._session(11)
        captain_attendance = attendance.with_user(self.captain)
        captain_attendance.action_set_recognized_hours(12, "credit full day")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 4, places=2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")

    def test_captain_cannot_increase_overtime_above_cap(self):
        attendance = self._session(11)
        captain_attendance = attendance.with_user(self.captain)
        with self.assertRaises(UserError):
            captain_attendance.action_captain_overtime(5, "above cap")
        captain_attendance.action_set_recognized_hours(6, "left early")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6, places=2)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 6, places=2)
        self.assertEqual(attendance.session_state, "validated")
        self.assertEqual(attendance.exception_code, "none")
        self.assertEqual(attendance.overtime_state, "not_required")
        self.assertEqual(attendance.overtime_candidate_hours, 0)
        self.assertTrue(attendance.hour_decision_ids)
        with self.assertRaises(UserError):
            captain_attendance.action_captain_overtime(3, "worked late")

    def test_reduce_hours_above_standard_keeps_overtime(self):
        attendance = self._session(20)
        captain_attendance = attendance.with_user(self.captain)
        captain_attendance.action_set_recognized_hours(14, "forgot checkout then left")
        self.assertEqual(attendance.session_state, "validated")
        self.assertEqual(attendance.exception_code, "none")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.overtime_candidate_hours, 6, places=2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        # Captain-entered total (14) is payroll truth: 8 regular + 6 OT, not clipped
        # to the automatic overtime policy cap.
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 6, places=2)
        self.assertAlmostEqual(attendance.overtime_case_ids.captain_hours, 6, places=2)
        self.assertEqual(attendance.overtime_case_ids.captain_user_id, self.captain)

    def test_reduce_then_time_correction_keeps_payroll(self):
        """Editing bounds after a reduce must not wipe payroll hours."""
        attendance = self._session(20)
        attendance.with_user(self.captain).action_set_recognized_hours(10, "real worked time")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 2, places=2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        proposed = attendance.check_in + timedelta(hours=10)
        attendance.with_user(self.captain).action_request_correction(
            "check_out", proposed, "align checkout"
        )
        self.assertEqual(attendance.effective_check_out, proposed)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 2, places=2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(
            attendance.payroll_regular_hours + attendance.payroll_overtime_hours,
            10,
            places=2,
        )

    def test_checkout_correction_on_open_shift_auto_approves_overtime(self):
        now = fields.Datetime.now()
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": now - timedelta(hours=11),
        })
        checkout = now
        attendance.with_user(self.captain).action_request_correction(
            "check_out", checkout, "left at gate"
        )
        self.assertEqual(attendance.check_out, checkout)
        self.assertEqual(attendance.work_status, "finished")
        self.assertEqual(attendance.employee_id.attendance_state, "checked_out")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 3, places=2)

    def test_captain_decides_several_overtime_shifts_at_once(self):
        # Fixture days are older than the captain window; window tests are separate.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        now = fields.Datetime.now()

        def shift(hours, end):
            attendance = self.env["hr.attendance"].create({
                "employee_id": self.employee.id,
                "check_in": end - timedelta(hours=hours),
            })
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
            return attendance

        first = shift(11, now - timedelta(days=4))
        second = shift(10, now - timedelta(days=3))
        short = shift(6, now - timedelta(days=2))
        selected = (first | second | short).with_user(self.captain)
        with self.assertRaises(UserError):
            short.with_user(self.captain).action_open_bulk_overtime_wizard()
        action = selected.action_open_bulk_overtime_wizard()
        wizard = self.env["hr.attendance.overtime.bulk.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({"reason": "approved together"})
        self.assertEqual(wizard.shift_count, 2)
        self.assertFalse(wizard.rejected)
        wizard.action_apply()
        self.assertEqual(first.overtime_state, "captain_reviewed")
        self.assertEqual(second.overtime_state, "captain_reviewed")
        self.assertEqual(first.session_state, "validated")
        self.assertEqual(second.session_state, "validated")
        self.assertAlmostEqual(first.overtime_case_ids.captain_hours, 3, places=2)
        self.assertAlmostEqual(second.overtime_case_ids.captain_hours, 2, places=2)
        self.assertAlmostEqual(first.payroll_overtime_hours, 3, places=2)
        self.assertEqual(short.overtime_state, "not_required")

    def test_captain_requests_time_corrections_for_several_shifts(self):
        # Fixture days are older than the captain window; window tests are separate.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        now = fields.Datetime.now()

        def shift(hours, end):
            attendance = self.env["hr.attendance"].create({
                "employee_id": self.employee.id,
                "check_in": end - timedelta(hours=hours),
            })
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
            return attendance

        first = shift(9, now - timedelta(days=3))
        second = shift(8, now - timedelta(days=2))
        closed = shift(7, now - timedelta(days=1))
        closed.with_user(self.officer).action_close_session()
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_open_bulk_correction_wizard()
        action = (first | second | closed).with_user(self.captain).action_open_bulk_correction_wizard()
        wizard = self.env["hr.attendance.correction.bulk.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({"reason": "left earlier"})
        self.assertEqual(len(wizard.line_ids), 2)
        originals = {line.attendance_id.id: line.attendance_id.check_out for line in wizard.line_ids}
        for line in wizard.line_ids:
            line.proposed_value = line.check_out - timedelta(hours=1)
        wizard.action_apply()
        for attendance in first | second:
            self.assertEqual(attendance.check_out, originals[attendance.id])
            correction = attendance.correction_ids.filtered(lambda item: item.state == "approved")
            self.assertEqual(correction.correction_type, "check_out")
            self.assertEqual(correction.proposed_value, originals[attendance.id] - timedelta(hours=1))
            self.assertEqual(correction.requester_id, self.captain)
            self.assertEqual(correction.decider_id, self.captain)
            self.assertEqual(attendance.effective_check_out, originals[attendance.id] - timedelta(hours=1))
            self.assertIn(attendance.session_state, ("validated", "corrected"))
        self.assertEqual(closed.session_state, "closed")
        self.assertFalse(closed.correction_ids)

    def test_captain_overtime_is_final_without_hr(self):
        # Fixture days are older than the captain window; window tests are separate.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        now = fields.Datetime.now()

        def shift(hours, end):
            attendance = self.env["hr.attendance"].create({
                "employee_id": self.employee.id,
                "check_in": end - timedelta(hours=hours),
            })
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
            attendance.with_user(self.captain).action_captain_overtime(2, "worked late")
            return attendance

        first = shift(12, now - timedelta(days=4))
        second = shift(11, now - timedelta(days=3))
        self.assertEqual(first.captain_overtime_reason, "worked late")
        self.assertEqual(first.overtime_state, "captain_reviewed")
        self.assertEqual(second.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(first.payroll_overtime_hours, 2, places=2)
        self.assertAlmostEqual(second.payroll_overtime_hours, 2, places=2)
        with self.assertRaises(UserError):
            (first | second).with_user(self.officer).action_open_bulk_hr_overtime_wizard()

    def test_hr_cannot_exceed_captain_overtime(self):
        attendance = self._session(11)
        attendance.with_user(self.captain).action_captain_overtime(2, "two hours")
        self.assertEqual(attendance.payroll_overtime_hours, 2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        with self.assertRaises(UserError):
            attendance.with_user(self.officer).action_hr_overtime(2, "already final")

    def test_captain_can_still_adjust_after_overtime_finalized(self):
        """captain_reviewed is captain-final for payroll, not a lock until HR closes."""
        # Fixture days are older than the captain window; window tests are separate.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        now = fields.Datetime.now()

        def shift(hours, end):
            attendance = self.env["hr.attendance"].create({
                "employee_id": self.employee.id,
                "check_in": end - timedelta(hours=hours),
            })
            attendance.with_context(attendance_original_punch=True).write({"check_out": end})
            return attendance

        attendance = shift(11, now - timedelta(days=4))
        captain = attendance.with_user(self.captain)
        captain.action_captain_overtime(2, "worked late")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 2, places=2)

        captain.action_captain_overtime(1, "revise overtime")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 1, places=2)

        captain.action_set_recognized_hours(6, "left early after all")
        self.assertEqual(attendance.session_state, "validated")
        self.assertEqual(attendance.overtime_state, "not_required")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6, places=2)
        self.assertEqual(attendance.payroll_overtime_hours, 0)

        long_shift = shift(11, now - timedelta(days=3))
        long_shift.with_user(self.captain).action_captain_overtime(3, "approved")
        self.assertEqual(long_shift.overtime_state, "captain_reviewed")
        proposed = long_shift.check_in + timedelta(hours=8)
        correction = long_shift.with_user(self.captain).action_request_correction(
            "check_out", proposed, "real checkout was earlier"
        )
        self.assertEqual(correction.state, "approved")
        self.assertEqual(long_shift.effective_check_out, proposed)
        self.assertEqual(long_shift.overtime_state, "not_required")
        self.assertEqual(long_shift.payroll_overtime_hours, 0)

        denied = shift(11, now - timedelta(days=2))
        denied.with_user(self.captain).action_captain_overtime(2, "approved")
        denied.with_user(self.captain).action_deny_session("wrong person")
        self.assertEqual(denied.session_state, "denied")
        self.assertEqual(denied.payroll_overtime_hours, 0)
        self.assertEqual(denied.overtime_case_ids.state, "captain_rejected")

        closed = shift(11, now - timedelta(days=1))
        closed.with_user(self.captain).action_captain_overtime(2, "approved")
        closed.with_user(self.officer).action_close_session()
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_set_recognized_hours(6, "too late")
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_deny_session("too late")
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_request_correction(
                "check_out", closed.check_in + timedelta(hours=8), "too late"
            )

    def test_deny_keeps_original_times_and_events(self):
        attendance = self._session(11)
        original_in = attendance.check_in
        original_out = attendance.check_out
        event = self.env["hr.attendance.event"].sudo().create({
            "employee_id": self.employee.id,
            "attendance_id": attendance.id,
            "event_type": "check_in",
            "result": "success",
            "source": "personal_web",
            "request_id": "session-deny-event",
        })
        attendance.with_user(self.captain).action_deny_session()
        self.assertEqual(attendance.session_state, "denied")
        self.assertEqual(attendance.recognized_regular_hours, 0)
        self.assertEqual(attendance.payroll_regular_hours, 0)
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        self.assertEqual(attendance.check_in, original_in)
        self.assertEqual(attendance.check_out, original_out)
        self.assertTrue(event.exists())
        with self.assertRaises(UserError):
            event.with_user(self.officer).unlink()

    def test_correction_does_not_overwrite_checkout(self):
        attendance = self._session(11)
        original_out = attendance.check_out
        proposed = attendance.check_in + timedelta(hours=8)
        correction = attendance.with_user(self.captain).action_request_correction(
            "check_out", proposed, "forgot the real checkout"
        )
        self.assertEqual(correction.requester_id, self.captain)
        self.assertEqual(correction.decider_id, self.captain)
        self.assertEqual(correction.state, "approved")
        self.assertEqual(attendance.check_out, original_out)
        self.assertEqual(attendance.effective_check_out, proposed)
        self.assertAlmostEqual(attendance.recognized_regular_hours, 8, places=2)
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        self.assertIn(attendance.session_state, ("validated", "corrected"))

    def test_correction_that_creates_overtime_is_auto_approved(self):
        """Captain-adjusted bounds that introduce OT count as already approved."""
        end = fields.Datetime.now() - timedelta(days=1)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": end - timedelta(hours=7),
        })
        attendance.with_context(attendance_original_punch=True).write({"check_out": end})
        self.assertEqual(attendance.overtime_state, "not_required")
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        proposed = attendance.check_in + timedelta(hours=10)
        attendance.with_user(self.captain).action_request_correction(
            "check_out", proposed, "real checkout was later"
        )
        self.assertEqual(attendance.effective_check_out, proposed)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 2, places=2)
        self.assertAlmostEqual(attendance.overtime_case_ids.captain_hours, 2, places=2)
        self.assertIn(attendance.session_state, ("validated", "corrected"))
        self.assertEqual(attendance.overtime_case_ids.captain_user_id, self.captain)

    def test_force_reclassify_without_correction_does_not_auto_approve_ot(self):
        attendance = self._session(11)
        self.assertEqual(attendance.overtime_state, "pending_captain")
        attendance._classify_session(force=True)
        self.assertEqual(attendance.overtime_state, "pending_captain")
        self.assertEqual(attendance.payroll_overtime_hours, 0)
        self.assertEqual(attendance.session_state, "pending_review")

    def test_correction_that_expands_overtime_approves_new_candidate(self):
        end = fields.Datetime.now() - timedelta(days=1)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": end - timedelta(hours=10),
        })
        attendance.with_context(attendance_original_punch=True).write({"check_out": end})
        attendance.with_user(self.captain).action_captain_overtime(1, "partial")
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 1, places=2)
        proposed = attendance.check_in + timedelta(hours=12)
        attendance.with_user(self.captain).action_request_correction(
            "check_out", proposed, "stayed longer"
        )
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 4, places=2)

    def test_closed_session_rejects_decisions(self):
        attendance = self._session(6)
        attendance.with_user(self.officer).action_close_session()
        with self.assertRaises(UserError):
            attendance.with_user(self.captain).action_set_recognized_hours(4, "too late")

    def test_hr_reopens_a_closed_session(self):
        attendance = self._session(11)
        attendance.with_user(self.captain).action_captain_overtime(2, "worked late")
        self.assertEqual(attendance.session_state, "validated")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        attendance.with_user(self.officer).action_close_session()
        self.assertEqual(attendance.session_state, "closed")
        self.assertEqual(attendance.overtime_state, "closed")
        with self.assertRaises(AccessError):
            attendance.with_user(self.captain).action_reopen_session()
        attendance.with_user(self.officer).action_reopen_session()
        self.assertEqual(attendance.session_state, "validated")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertEqual(attendance.overtime_case_ids.state, "captain_reviewed")
        self.assertAlmostEqual(attendance.overtime_case_ids.captain_hours, 2, places=2)

    def test_original_timestamps_cannot_be_edited(self):
        attendance = self._session(6)
        with self.assertRaises(UserError):
            attendance.with_user(self.officer).write({
                "check_out": fields.Datetime.now(),
            })

    def test_checkout_correction_closes_forgotten_open_shift(self):
        attendance = self._session(13, check_out=False)
        self.assertEqual(attendance.work_status, "at_work")
        checkout = attendance.check_in + timedelta(hours=9)
        correction = attendance.with_user(self.captain).action_request_correction(
            "check_out", checkout, "left at the end of the shift"
        )
        self.assertEqual(correction.state, "approved")
        self.assertEqual(attendance.check_out, checkout)
        self.assertEqual(attendance.effective_check_out, checkout)
        self.assertEqual(attendance.out_mode, "manual")
        self.assertEqual(attendance.work_status, "finished")
        self.assertEqual(attendance.employee_id.attendance_state, "checked_out")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 8, places=4)
        self.assertAlmostEqual(attendance.overtime_candidate_hours, 1, places=4)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        with self.assertRaises(UserError):
            self._session(1, check_out=False).with_user(self.captain).action_request_correction(
                "check_out",
                fields.Datetime.now() + timedelta(hours=1),
                "future",
            )

    def test_deny_open_shift_marks_finished(self):
        attendance = self._session(13, check_out=False)
        self.assertEqual(attendance.work_status, "at_work")
        self.assertEqual(attendance.employee_id.attendance_state, "checked_in")
        attendance.with_user(self.captain).action_deny_session("wrong person")
        self.assertEqual(attendance.session_state, "denied")
        self.assertTrue(attendance.check_out)
        self.assertEqual(attendance.work_status, "finished")
        self.assertEqual(attendance.employee_id.attendance_state, "checked_out")
        self.assertEqual(attendance.recognized_regular_hours, 0)
        self.assertEqual(attendance.payroll_regular_hours, 0)

    def test_missing_checkout_is_flagged_without_inventing_time(self):
        attendance = self._session(13, check_out=False)
        self.assertFalse(attendance.check_out)
        self.assertEqual(attendance.exception_code, "missing_checkout")
        self.assertEqual(attendance.session_state, "pending_review")
        self.assertEqual(attendance.recognized_regular_hours, 0)

    def test_hr_can_restore_denied_session_without_deleting_history(self):
        attendance = self._session(6)
        attendance.with_user(self.captain).action_deny_session("wrong person")
        with self.assertRaises(AccessError):
            attendance.with_user(self.captain).action_restore_session(6, "captain cannot restore")
        attendance.with_user(self.officer).action_restore_session(5, "confirmed part of the shift")
        self.assertEqual(len(attendance.hour_decision_ids), 2)
        self.assertAlmostEqual(attendance.recognized_regular_hours, 5, places=2)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 5, places=2)

    def _open_hours_wizard(self, attendance, **extra):
        action = attendance.with_user(self.captain).action_open_correction_wizard()
        values = dict(extra)
        values.setdefault("reason", "adjust hours")
        return self.env["hr.attendance.correction.wizard"].with_user(
            self.captain
        ).with_context(**action["context"]).create(values)

    def test_reduce_hours_buttons_removed_from_views(self):
        portal = self.env.ref("hr_attendance_portal.view_hr_attendance_form_portal")
        captain = self.env.ref("hr_attendance_portal.view_hr_attendance_form_captain")
        sessions = self.env.ref("hr_attendance_portal.view_attendance_tree_captain_session")
        self.assertNotIn("action_open_reduce_wizard", portal.arch)
        self.assertNotIn("action_open_bulk_reduce_wizard", sessions.arch)
        self.assertIn("Adjust Work Hours", portal.arch)
        self.assertNotIn("action_open_correction_wizard", captain.arch)
        arch, _view = self.env["hr.attendance"]._get_view(
            view_id=captain.id, view_type="form"
        )
        correction = arch.xpath("//button[@name='action_open_correction_wizard']")
        self.assertEqual(
            len(correction),
            2,
            "header + phone sheet only; captain inherit must not duplicate portal buttons",
        )

    def test_portal_shift_detail_shows_proposed_overtime_readouts(self):
        """Captain shift detail must show portal OT summary; only core Odoo extra-hours UI stays hidden."""
        portal = self.env.ref("hr_attendance_portal.view_hr_attendance_form_portal")
        root = etree.fromstring(portal.arch.encode())
        candidate = root.xpath("//field[@name='overtime_candidate_hours']")
        self.assertEqual(len(candidate), 1)
        self.assertNotEqual(candidate[0].get("invisible"), "1")
        self.assertEqual(candidate[0].get("widget"), "float_time")
        ot_state = root.xpath("//field[@name='overtime_state']")
        self.assertEqual(len(ot_state), 1)
        self.assertNotEqual(ot_state[0].get("invisible"), "1")
        payroll_ot = root.xpath("//field[@name='payroll_overtime_hours']")
        self.assertEqual(len(payroll_ot), 1)
        self.assertNotEqual(payroll_ot[0].get("invisible"), "1")

    def test_portal_shift_detail_hides_core_overtime_details_notebook(self):
        """Core Odoo 19 Overtime Details tab must be removed; portal Hour Decisions notebook stays."""
        portal = self.env.ref("hr_attendance_portal.view_hr_attendance_form_portal")
        root = etree.fromstring(portal.arch.encode())
        hide_ot_nb = root.xpath(
            "//xpath[@expr=\"//notebook[.//field[@name='linked_overtime_ids']]\"]"
        )
        self.assertEqual(len(hide_ot_nb), 1)
        self.assertEqual(hide_ot_nb[0].get("position"), "replace")
        hour_decisions = root.xpath("//page[@name='hour_decisions']")
        self.assertEqual(len(hour_decisions), 1)
        captain = self.env.ref("hr_attendance_portal.view_hr_attendance_form_captain")
        arch, _view = self.env["hr.attendance"]._get_view(
            view_id=captain.id, view_type="form"
        )
        merged = arch if hasattr(arch, "xpath") else etree.fromstring(arch)
        ot_pages = merged.xpath("//page[contains(@string, 'Overtime Details')]")
        self.assertEqual(
            ot_pages,
            [],
            "merged captain shift form must not expose core Overtime Details tab",
        )

    def test_adjust_work_hours_wizard_punch_recomputes_total(self):
        attendance = self._session(11)
        action = attendance.with_user(self.captain).action_open_correction_wizard()
        self.assertEqual(action["res_model"], "hr.attendance.correction.wizard")
        proposed = attendance.check_in + timedelta(hours=8)
        wizard = self._open_hours_wizard(
            attendance,
            adjustment_mode="punch",
            proposed_check_out=proposed,
            reason="align checkout",
        )
        wizard.action_apply()
        self.assertEqual(attendance.effective_check_out, proposed)
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertEqual(attendance.payroll_overtime_hours, 0)

    def test_adjust_work_hours_wizard_sets_recognized_total_up_or_down(self):
        attendance = self._session(11)
        attendance.with_user(self.captain).action_set_recognized_hours(6, "left early")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 6, places=2)
        action = attendance.with_user(self.captain).action_open_reduce_wizard()
        self.assertEqual(action["context"]["default_adjustment_mode"], "recognized")
        wizard = self.env["hr.attendance.correction.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({"reason": "stayed longer", "recognized_hours": 9})
        self.assertEqual(wizard.adjustment_mode, "recognized")
        wizard.action_apply()
        self.assertAlmostEqual(attendance.payroll_regular_hours, 8, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 1, places=2)
        self.assertEqual(attendance.overtime_state, "captain_reviewed")

    def test_adjust_work_hours_quick_buttons_nudge_recognized(self):
        attendance = self._session(11)
        action = attendance.with_user(self.captain).action_open_correction_wizard()
        wizard = self.env["hr.attendance.correction.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({"reason": "nudge", "recognized_hours": 8})
        wizard.with_context(nudge_hours=1).action_nudge_recognized()
        self.assertFalse(wizard._fields["reason"].readonly)
        self.assertAlmostEqual(wizard.recognized_hours, 9, places=4)
        self.assertEqual(wizard.adjustment_mode, "recognized")
        wizard.write({"reason": "typed after nudge"})
        self.assertEqual(wizard.reason, "typed after nudge")
        wizard.with_context(nudge_hours=5).action_nudge_recognized()
        self.assertAlmostEqual(wizard.recognized_hours, 14, places=4)
        wizard.with_context(nudge_hours=-50).action_nudge_recognized()
        self.assertAlmostEqual(wizard.recognized_hours, 0, places=4)

    def test_recognized_total_on_pending_ot_uses_elapsed_and_settles(self):
        """12h30 on a 12h standard must not stay chờ duyệt làm thêm."""
        self.company.attendance_standard_hours = 12.0
        self.company.attendance_overtime_cap_hours = 7.0
        attendance = self._session(12.5)
        self.assertEqual(attendance.overtime_state, "pending_captain")
        self.assertAlmostEqual(attendance._current_recognized_total(), 12.5, places=2)
        wizard = self.env["hr.attendance.correction.wizard"].with_user(self.captain).with_context(
            default_attendance_id=attendance.id,
            default_adjustment_mode="recognized",
        ).create({"reason": "set twelve thirty", "recognized_hours": 12.5})
        wizard.action_apply()
        self.assertNotIn(attendance.overtime_state, ("pending_captain", "pending_hr_review"))
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(attendance.payroll_regular_hours, 12, places=2)
        self.assertAlmostEqual(attendance.payroll_overtime_hours, 0.5, places=2)
        self.assertEqual(attendance.session_state, "validated")

        under = self._session(12.5)
        under.with_user(self.captain).action_set_recognized_hours(12.0, "cap at standard")
        self.assertEqual(under.overtime_state, "not_required")
        self.assertEqual(under.payroll_overtime_hours, 0)
        self.assertIn(under.session_state, ("validated", "corrected"))

    def test_review_overtime_hidden_after_captain_approved(self):
        attendance = self._session(11)
        captain = attendance.with_user(self.captain)
        self.assertTrue(captain.can_review_overtime)
        self.assertTrue(captain.can_decide_session)
        captain.action_captain_overtime(2, "approved")
        self.assertEqual(attendance.overtime_state, "captain_reviewed")
        self.assertFalse(captain.can_review_overtime)
        self.assertTrue(captain.can_decide_session)

    def test_adjust_work_hours_hidden_on_denied_and_closed(self):
        denied = self._session(11)
        denied.with_user(self.captain).action_deny_session("wrong person")
        action = denied.with_user(self.captain).action_open_correction_wizard()
        self.assertEqual(action["context"]["default_adjustment_mode"], "punch")
        self.assertFalse(action["context"]["default_can_set_recognized_hours"])
        wizard = self.env["hr.attendance.correction.wizard"].with_user(self.captain).with_context(
            **action["context"]
        ).create({
            "reason": "cannot change hours",
            "adjustment_mode": "recognized",
            "recognized_hours": 4,
        })
        self.assertFalse(wizard.can_set_recognized_hours)
        with self.assertRaises(UserError):
            wizard.action_apply()

        closed = self._session(6)
        closed.with_user(self.officer).action_close_session()
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_open_correction_wizard()
        with self.assertRaises(UserError):
            closed.with_user(self.captain).action_open_reduce_wizard()

    def test_denied_session_visible_on_approved_list_for_denying_captain(self):
        attendance = self._session(6)
        attendance.with_user(self.captain).action_deny_session("mistake")
        action = self.env.ref("hr_attendance_portal.action_hr_overtime_approved")
        domain = safe_eval(action.domain, {"uid": self.captain.id})
        found = self.env["hr.attendance"].with_user(self.captain).search(
            [("id", "=", attendance.id)] + domain
        )
        self.assertTrue(found)
        self.assertEqual(attendance.approved_list_status, "denied")

    def test_captain_can_undo_own_deny_with_audit(self):
        attendance = self._session(6)
        attendance.with_user(self.captain).action_deny_session("wrong person")
        self.assertTrue(attendance.can_undo_deny)
        attendance.with_user(self.captain).action_undo_deny_session(6, "denied by mistake")
        self.assertEqual(attendance.session_state, "validated")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6, places=2)
        types = attendance.hour_decision_ids.mapped("decision_type")
        self.assertIn("deny_session", types)
        self.assertIn("undo_deny", types)
        undo = attendance.hour_decision_ids.filtered(
            lambda d: d.decision_type == "undo_deny"
        )
        self.assertEqual(undo.role, "captain")
        self.assertEqual(len(attendance.hour_decision_ids), 2)

    def test_captain_cannot_undo_deny_on_closed_session(self):
        attendance = self._session(6)
        attendance.with_user(self.captain).action_deny_session("wrong person")
        attendance.with_user(self.officer).action_close_session()
        with self.assertRaises(UserError):
            attendance.with_user(self.captain).action_undo_deny_session(6, "too late")

    def test_captain_can_change_shifts_in_four_day_window(self):
        for days in (3, 2, 1, 0):
            attendance = self._session_days_ago(days, 6)
            captain = attendance.with_user(self.captain)
            self.assertTrue(captain.can_decide_session, days)
            captain.action_set_recognized_hours(4, "inside the four-day window")
            self.assertAlmostEqual(attendance.recognized_regular_hours, 4, places=2)

    def test_captain_cannot_change_shifts_older_than_four_days_but_hr_can(self):
        attendance = self._session_days_ago(4, 9)
        captain = attendance.with_user(self.captain)
        self.assertFalse(captain.can_decide_session)
        self.assertFalse(captain.can_review_overtime)
        for method, args in (
            ("action_set_recognized_hours", (6, "too old")),
            ("action_deny_session", ("too old",)),
            ("action_captain_overtime", (1, "too old")),
            ("action_request_correction", (
                "check_out", attendance.check_in + timedelta(hours=8), "too old",
            )),
            ("action_open_correction_wizard", ()),
            ("action_open_deny_wizard", ()),
            ("action_open_overtime_wizard", ()),
        ):
            with self.assertRaisesRegex(UserError, "Only HR", msg=method):
                getattr(captain, method)(*args)
        # HR is not limited by the captain's edit window.
        self.assertTrue(attendance.with_user(self.officer).can_decide_session)
        attendance.with_user(self.officer).action_set_recognized_hours(6, "HR correction")
        self.assertAlmostEqual(attendance.recognized_regular_hours, 6, places=2)

    def test_captain_cannot_undo_deny_on_shift_older_than_four_days(self):
        attendance = self._session_days_ago(4, 6)
        self.env["hr.attendance.hour.decision"].sudo().create({
            "attendance_id": attendance.id,
            "decision_type": "deny_session",
            "regular_before": 8.0,
            "regular_after": 0.0,
            "reason": "seed deny",
            "user_id": self.captain.id,
            "role": "captain",
        })
        attendance.sudo()._apply_session_vals({
            "session_state": "denied",
            "recognized_regular_hours": 0.0,
        })
        attendance.invalidate_recordset(["hour_decision_ids", "can_undo_deny"])
        captain = attendance.with_user(self.captain)
        self.assertFalse(captain.can_undo_deny)
        with self.assertRaisesRegex(UserError, "Only HR"):
            captain.action_undo_deny_session(6, "too old")

    def test_captain_edit_window_follows_company_setting(self):
        self.company.attendance_captain_edit_days = 1
        inside = self._session_days_ago(1, 6)
        outside = self._session_days_ago(2, 6)
        self.assertTrue(inside.with_user(self.captain).can_decide_session)
        self.assertFalse(outside.with_user(self.captain).can_decide_session)
        with self.assertRaisesRegex(UserError, "Only HR"):
            outside.with_user(self.captain).action_set_recognized_hours(4, "too old")

    def test_captain_edit_first_day_reads_company_setting(self):
        attendance_model = self.env["hr.attendance"]
        today = attendance_model._local_day(fields.Datetime.now())
        for days in (0, 1, 7):
            self.company.attendance_captain_edit_days = days
            self.assertEqual(
                attendance_model._captain_edit_first_day(),
                today - timedelta(days=days),
            )

    def test_captain_edit_window_rejects_negative_days(self):
        with self.assertRaises(ValidationError):
            self.company.attendance_captain_edit_days = -1
