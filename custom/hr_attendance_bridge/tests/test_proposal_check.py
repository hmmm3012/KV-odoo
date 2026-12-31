# -*- coding: utf-8 -*-

import json
import time
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import HttpCase, tagged

from .test_platform_user_lookup import SECRET, sign
from .test_proposal_writes import ProposalCase

HOURS = "attendance.set_recognized_hours"
CLOSE = "attendance.offsystem_close"


class CheckCase(ProposalCase):
    def _check(self, user, action, args):
        result = self._bridge(user).check_proposal({"action_type": action, "arguments": args})
        self.assertEqual(result["action_type"], action)
        self.assertEqual(result["ok"], all(item["ok"] for item in result["items"]))
        return result["items"]

    def _assert_code(self, code, user, action, args, hr_can_do=False):
        [item] = self._check(user, action, args)
        self.assertEqual((item["ok"], item["code"]), (not code, code), item)
        self.assertEqual(item["hr_can_do"], hr_can_do)
        self.assertEqual(bool(item["message"]), bool(code))
        return item

    def _move(self, shift, days):
        shift.with_context(attendance_original_punch=True).write({
            "check_in": shift.check_in - timedelta(days=days),
            "check_out": shift.check_out - timedelta(days=days),
        })


@tagged("post_install", "-at_install")
class TestCheckOffsystemClose(CheckCase):
    def setUp(self):
        super().setUp()
        self.supporter = self.env["hr.employee"].create({
            "name": "Visiting Worker",
            "emp_code": "KV-PROP-050",
            "company_id": self.company.id,
            "department_id": self.other_yard.id,
        })
        self.supporter.attendance_manager_id = self.officer

    def _args(self, employee, start=8, end=4, **extra):
        now = fields.Datetime.now().replace(microsecond=0)
        return {
            "emp_code": employee.emp_code,
            "yard": self.yard.name,
            "check_in": fields.Datetime.to_string(now - timedelta(days=2, hours=start)) + "Z",
            "check_out": fields.Datetime.to_string(now - timedelta(days=2, hours=end)) + "Z",
            **extra,
        }

    def _visit(self):
        """A shift at our yard, so the captain may read the supporter."""
        shift = self.env["hr.attendance"].create({
            "employee_id": self.supporter.id,
            "check_in": fields.Datetime.now() - timedelta(days=4, hours=8),
            "check_out": fields.Datetime.now() - timedelta(days=4),
            "in_department_id": self.yard.id,
            "in_location_id": self.yard.attendance_location_id.id,
        })
        self.env.invalidate_all()
        return shift

    def test_own_employee_is_allowed_and_nothing_is_written(self):
        Close = self.env["hr.attendance.offsystem.close"]
        Proposal = self.env["hr.attendance.bridge.proposal"]
        Shift = self.env["hr.attendance"]
        before = [model.search_count([]) for model in (Close, Proposal, Shift)]
        # The agent checks before it asks for the reason.
        self._assert_code("", self.captain, CLOSE, self._args(self.employee))
        self.assertEqual([model.search_count([]) for model in (Close, Proposal, Shift)], before)
        self._write(self.captain, CLOSE, self._args(self.employee, reason="lý do thử"))

    def test_supporter_is_refused_for_captain_like_the_write(self):
        self._visit()
        args = self._args(self.supporter)
        item = self._assert_code("employee_not_in_yard", self.captain, CLOSE, args, hr_can_do=True)
        self.assertIn("không thuộc bãi xe đã chọn", item["message"])
        self._refused_on_execute(self.captain, CLOSE, {**args, "reason": "lý do thử"}, status=400)

    def test_supporter_is_allowed_for_hr_like_the_write(self):
        self.officer.hr_authorized_department_ids = self.yard | self.other_yard
        args = self._args(self.supporter)
        self._assert_code("", self.officer, CLOSE, args)
        self._write(self.officer, CLOSE, {**args, "reason": "lý do thử"})

    def test_employee_the_captain_cannot_read(self):
        item = self._assert_code("employee_not_found", self.captain, CLOSE, self._args(self.supporter))
        self.assertNotIn(self.supporter.name, item["message"])

    def test_yard_of_another_captain(self):
        args = {**self._args(self.employee), "yard": self.other_yard.name}
        self._assert_code("forbidden", self.captain, CLOSE, args)

    def test_conflicting_shifts(self):
        args = self._args(self.employee, start=48, end=40)
        self._write(self.captain, CLOSE, {**args, "reason": "lý do thử"})
        self._assert_code("overlapping_shift", self.captain, CLOSE, args)
        shift = self.env["hr.attendance"].search([("employee_id", "=", self.employee.id)])
        shift._apply_session_vals({"payroll_regular_hours": 0.0, "payroll_overtime_hours": 0.0})
        self._assert_code("overlapping_zero_hour_shift", self.captain, CLOSE, args)
        shift._apply_session_vals({"session_state": "denied"})
        self._assert_code("overlapping_denied_shift", self.captain, CLOSE, args)
        self._refused_on_execute(self.captain, CLOSE, {**args, "reason": "lý do thử"}, status=400)

    def test_open_shift(self):
        shift = self._shift(open_shift=True)
        shift.with_context(attendance_original_punch=True).write({
            "check_in": shift.check_in - timedelta(days=5),
        })
        args = self._args(self.employee)
        self._assert_code("open_shift", self.captain, CLOSE, args)
        self._refused_on_execute(self.captain, CLOSE, {**args, "reason": "lý do thử"}, status=400)

    def test_future_time(self):
        self._assert_code(
            "invalid_input", self.captain, CLOSE, self._args(self.employee, end=-72)
        )

    def test_batch_reports_each_person(self):
        self._visit()
        items = self._check(self.captain, CLOSE, {
            "items": [self._args(self.employee), self._args(self.supporter)],
        })
        self.assertEqual([item["code"] for item in items], ["", "employee_not_in_yard"])
        self.assertEqual([item["emp_code"] for item in items], ["KV-PROP-001", "KV-PROP-050"])


@tagged("post_install", "-at_install")
class TestCheckShift(CheckCase, HttpCase):
    def _hours(self, shift, **extra):
        args = self._on(shift, hours=7, **extra)
        args.pop("reason")
        return args

    def test_own_shift(self):
        shift = self._shift()
        self._assert_code("", self.captain, HOURS, self._hours(shift))
        self.assertFalse(shift.hour_decision_ids)

    def test_outside_edit_window(self):
        shift = self._shift()
        self._move(shift, 6)
        item = self._assert_code(
            "outside_edit_window", self.captain, HOURS, self._hours(shift), hr_can_do=True
        )
        self.assertIn("5 ngày", item["message"])
        self._assert_code("", self.officer, HOURS, self._hours(shift))

    def test_shift_validated_by_another_yard(self):
        # Started at our yard, approved by the other one: readable, not editable.
        shift = self._shift()
        shift.sudo().validating_department_manual_id = self.other_yard
        self._assert_code("other_yard", self.captain, HOURS, self._hours(shift), hr_can_do=True)
        self._refused(
            self._create, self.captain, HOURS, self._on(shift, hours=7), status=403
        )

    def test_closed_and_denied(self):
        shift = self._shift()
        shift._apply_session_vals({"session_state": "closed"})
        self._assert_code("closed", self.captain, HOURS, self._hours(shift))
        shift._apply_session_vals({"session_state": "denied"})
        self._assert_code("denied", self.captain, HOURS, self._hours(shift))

    def test_undo_deny(self):
        shift = self._shift()
        args = self._hours(shift)
        self._assert_code("not_denied", self.captain, "attendance.undo_deny", args)
        shift.with_user(self.same_yard_captain).action_deny_session("lý do thử")
        self._assert_code("", self.same_yard_captain, "attendance.undo_deny", args)
        self._assert_code(
            "not_own_denial", self.captain, "attendance.undo_deny", args, hr_can_do=True
        )
        self._assert_code(
            "hr_only", self.captain, "attendance.restore", args, hr_can_do=True
        )

    def test_missing_shift(self):
        args = {"emp_code": self.employee.emp_code, "date": "2020-01-01", "hours": 7}
        self._assert_code("shift_not_found", self.captain, HOURS, args)

    def test_http_route(self):
        shift = self._shift()
        body = json.dumps({"action_type": HOURS, "arguments": self._hours(shift)})
        with patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": SECRET}):
            route = "/attendance/proposals/check"
            self.assertEqual(self.url_open(route, data=body).status_code, 401)
            token = sign({
                "sub": "test",
                "aud": "odoo-agent",
                "odoo_uid": self.captain.id,
                "exp": int(time.time()) + 60,
            })
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            response = self.url_open(route, data=body, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["ok"])
            bad = self.url_open(route, data='{"action_type": "nope"}', headers=headers)
            self.assertEqual(bad.status_code, 400)
