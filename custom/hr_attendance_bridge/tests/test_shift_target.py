# -*- coding: utf-8 -*-

from datetime import datetime, time, timedelta

import pytz

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    PORTAL_TZ,
    BridgeHttpError,
)


@tagged("post_install", "-at_install")
class TestAttendanceBridgeShiftTarget(TransactionCase):
    """One employee, three shifts that start on the same day."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        company.attendance_standard_hours = 8.0
        company.attendance_captain_edit_days = 10
        cls.yard = cls.env["hr.department"].create(
            {"name": "Target Yard", "company_id": company.id}
        )
        cls.other_yard = cls.env["hr.department"].create(
            {"name": "Target Other Yard", "company_id": company.id}
        )
        cls.employee = cls._employee("Test Ca Ba", "TST-S-001", cls.yard)
        cls.stranger = cls._employee("Test Ca Khác", "TST-S-002", cls.other_yard)
        cls.day = datetime.now(PORTAL_TZ).date() - timedelta(days=3)
        cls.zero = cls._shift(cls.employee, cls.yard, (13, 56), (13, 56, 40))
        cls.evening = cls._shift(cls.employee, cls.yard, (13, 56, 50), (22, 20))
        cls.night = cls._shift(cls.employee, cls.yard, (22, 20, 30), (7, 20), 1)
        cls.foreign = cls._shift(cls.stranger, cls.other_yard, (22, 20), (23, 0))
        cls.captain = new_test_user(
            cls.env,
            login="target_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.yard

    @classmethod
    def _employee(cls, name, code, department):
        return cls.env["hr.employee"].create({
            "name": name,
            "emp_code": code,
            "company_id": cls.env.company.id,
            "department_id": department.id,
        })

    @classmethod
    def _utc(cls, clock, plus=0):
        local = datetime.combine(cls.day + timedelta(days=plus), time(*clock))
        return PORTAL_TZ.localize(local).astimezone(pytz.UTC).replace(tzinfo=None)

    @classmethod
    def _shift(cls, employee, department, start, end, plus=0):
        attendance = cls.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": cls._utc(start),
            "in_department_id": department.id,
            "out_department_id": department.id,
        })
        attendance.with_context(attendance_original_punch=True).write(
            {"check_out": cls._utc(end, plus)}
        )
        return attendance

    def _bridge(self):
        return self.env["hr.attendance.bridge"].with_user(self.captain)

    def _args(self, **extra):
        return {
            "emp_code": "TST-S-001",
            "date": fields.Date.to_string(self.day),
            "reason": "chấm nhầm",
            **extra,
        }

    def _propose(self, action="attendance.deny", **extra):
        return self._bridge().create_proposal({
            "action_type": action,
            "summary": "Từ chối ca thử",
            "arguments": self._args(**extra),
        })

    def _target(self, result):
        return self.env["hr.attendance.bridge.proposal"].browse(int(result["id"])).attendance_id

    def _confirm(self, result):
        self._bridge().claim_proposal(result["id"], {"idempotency_key": "k1"})
        return self._bridge().execute_proposal(result["id"], {"idempotency_key": "k1"})

    def _refused(self, code, **extra):
        with self.assertRaises(BridgeHttpError) as caught:
            self._propose(**extra)
        self.assertEqual((caught.exception.status, caught.exception.code), (400, code))
        return caught.exception

    def test_ambiguous_day_lists_the_shifts(self):
        error = self._refused("shift_ambiguous")
        self.assertEqual(len(error.extra["options"]), 3)
        self.assertIn("22:20", error.message)
        self.assertNotIn(str(self.night.id), error.message)

    def test_start_time_targets_one_shift(self):
        result = self._propose(shift_start="22:20")
        self.assertEqual(self._target(result), self.night)
        self.assertIn("22:20", result["shift"])
        self.assertIn("07:20", result["shift"])
        self._confirm(result)
        self.assertEqual(self.night.session_state, "denied")
        self.assertNotEqual(self.evening.session_state, "denied")
        self.assertNotEqual(self.zero.session_state, "denied")

    def test_same_start_needs_the_end(self):
        self.assertEqual(len(self._refused("shift_ambiguous", shift_start="13:56").extra["options"]), 2)
        # The night shift turns into regular hours when this one is denied.
        result = self._propose(
            shift_start="13:56", shift_end="22:20", allow_lower_overtime=True
        )
        self.assertEqual(self._target(result), self.evening)

    def test_id_must_belong_to_employee_day_and_times(self):
        self.assertEqual(self._target(self._propose(attendance_id=self.zero.id)), self.zero)
        self._refused("shift_not_found", attendance_id=self.foreign.id)
        self._refused("shift_not_found", attendance_id=self.night.id, shift_start="13:56")
        self._refused("shift_not_found", shift_start="09:00")
        self._refused("invalid_input", shift_start="chín giờ")
        self._refused("invalid_input", attendance_id="abc")

    def test_every_session_action_accepts_a_target(self):
        cases = {
            "attendance.set_recognized_hours": {"hours": 7.5},
            "attendance.confirm_checkout": {"check_out": "2026-01-01T00:00:00Z"},
            "attendance.correct_boundary": {
                "correction_type": "check_out",
                "proposed": fields.Datetime.to_string(self._utc((7, 0), 1)),
            },
            "attendance.deny": {},
        }
        for action, extra in cases.items():
            result = self._propose(
                action, shift_start="22:20", allow_lower_overtime=True, **extra
            )
            self.assertEqual(self._target(result), self.night, action)

    def test_ordinary_actions_need_no_flag(self):
        """No overtime is lost here: the night shift keeps its hours."""
        # Correcting one shift also approves the pending overtime of that day, up to the cap.
        self.env.company.attendance_overtime_cap_hours = 12.0
        night_hours = self._night_overtime()
        checkout = fields.Datetime.to_string(self._utc((22, 20)))
        cases = (
            ("attendance.confirm_checkout", self.evening, {"check_out": checkout}),
            ("attendance.correct_boundary", self.evening, {
                "correction_type": "check_out", "proposed": checkout,
            }),
            ("attendance.set_recognized_hours", self.evening, {"hours": 8.5}),
            ("attendance.deny", self.zero, {}),
        )
        for action, shift, extra in cases:
            with self.subTest(action=action):
                result = self._propose(action, attendance_id=shift.id, **extra)
                self.assertEqual(self._target(result), shift)
                self.assertEqual(self._confirm(result)["status"], "confirmed")
                self.assertEqual(self._night_overtime(), night_hours)

    def test_deny_with_its_own_overtime_needs_no_flag(self):
        self.assertGreater(self._night_overtime(), 0.0)
        self._confirm(self._propose(shift_start="22:20"))
        self.assertEqual(self.night.session_state, "denied")

    def _night_overtime(self):
        self.env.invalidate_all()
        totals = self._bridge()._hour_totals(self.night)
        return totals["overtime_pending_hours"] + totals["overtime_approved_hours"]

    def test_confirm_refuses_a_shift_that_changed(self):
        result = self._propose(shift_start="22:20")
        self.night.sudo()._apply_session_vals(
            {"effective_check_out": self._utc((8, 0), 1)}
        )
        with self.assertRaises(BridgeHttpError) as caught:
            self._confirm(result)
        self.assertEqual(caught.exception.status, 400)
        self.assertNotEqual(self.night.session_state, "denied")

    def test_confirm_refuses_after_access_is_lost(self):
        result = self._propose(shift_start="22:20")
        self.captain.hr_authorized_department_ids = self.other_yard
        with self.assertRaises(BridgeHttpError) as caught:
            self._confirm(result)
        self.assertEqual(caught.exception.status, 403)
        self.assertNotEqual(self.night.session_state, "denied")

    def test_batch_targets_each_item(self):
        result = self._bridge().create_proposal({
            "action_type": "attendance.deny",
            "summary": "Từ chối 2 ca",
            "arguments": {
                "items": [
                    self._args(shift_start="13:56", shift_end="13:56"),
                    self._args(shift_start="22:20"),
                ]
            },
        })
        self._confirm(result)
        self.assertEqual(self.zero.session_state, "denied")
        self.assertEqual(self.night.session_state, "denied")
        self.assertNotEqual(self.evening.session_state, "denied")

    def test_detail_accepts_a_target(self):
        detail = self._bridge().lookup_shift_detail(
            {**self._args(), "shift_start": "22:20"}
        )["detail"]
        self.assertEqual(detail["attendance_id"], self.night.id)
