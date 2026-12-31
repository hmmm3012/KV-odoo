# -*- coding: utf-8 -*-

from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.tools.sql import set_not_null, table_columns

from .test_proposal_writes import ProposalCase

CAPTAIN_OT = "attendance.captain_overtime"
HR_OT = "attendance.hr_overtime"


@tagged("post_install", "-at_install")
class TestOvertimeReason(ProposalCase):
    """A 10-hour shift: 8 hours and 2 hours of overtime to approve."""

    def setUp(self):
        super().setUp()
        self.shift = self._shift(hours=10)
        self.case = self.shift.overtime_case_ids
        self.assertEqual(self.case.candidate_hours, 2.0)

    def _args(self, hours, **extra):
        args = self._on(self.shift, hours=hours, **extra)
        if "reason" not in extra:
            args.pop("reason")
        return args

    def test_full_approval_needs_no_reason(self):
        self._write(self.captain, CAPTAIN_OT, self._args(2))
        self.assertEqual(self.shift.payroll_overtime_hours, 2.0)
        decision = self.case.decision_ids
        self.assertEqual(
            (decision.user_id, decision.hours_before, decision.hours_after, decision.decision_type),
            (self.captain, 0.0, 2.0, "captain_approve"),
        )
        self.assertTrue(decision.decided_at)
        self.assertFalse(decision.reason)
        self.assertFalse(self.case.captain_reason)

    def test_going_back_to_the_old_module_is_possible(self):
        self._write(self.captain, CAPTAIN_OT, self._args(2))
        self.case.sudo().state = "pending_hr_review"
        self._write(self.officer, HR_OT, self._args(2))
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT reason FROM hr_attendance_overtime_decision WHERE case_id = %s",
            (self.case.id,),
        )
        self.assertEqual(self.env.cr.fetchall(), [("",), ("",)])
        # The old module requires the column and sets this again when it is loaded.
        set_not_null(self.env.cr, "hr_attendance_overtime_decision", "reason")
        columns = table_columns(self.env.cr, "hr_attendance_overtime_decision")
        self.assertEqual(columns["reason"]["is_nullable"], "NO")

    def test_the_schema_is_unchanged(self):
        columns = table_columns(self.env.cr, "hr_attendance_overtime_decision")
        self.assertEqual(columns["reason"]["is_nullable"], "NO")

    def test_a_given_reason_is_kept(self):
        self._write(self.captain, CAPTAIN_OT, self._args(2, reason="lý do thử"))
        self.assertEqual(self.case.decision_ids.reason, "lý do thử")

    def test_approval_up_to_the_policy_cap_is_in_full(self):
        self.company.attendance_overtime_cap_hours = 2.0
        self.case.sudo().candidate_hours = 3.0
        self._write(self.captain, CAPTAIN_OT, self._args(2))

    def test_lowering_or_refusing_needs_a_reason(self):
        for args in (self._args(1.5), self._args(0), self._args(2, rejected=True)):
            self._refused(self._create, self.captain, CAPTAIN_OT, args, status=400)
            with self.assertRaises(UserError):
                self.shift.with_user(self.captain).action_captain_overtime(
                    args["hours"], " ", rejected=args.get("rejected", False)
                )
        self.assertFalse(self.case.decision_ids)

    def test_lowering_an_earlier_approval_needs_a_reason(self):
        self._write(self.captain, "attendance.set_recognized_hours", self._args(11, reason="lý do thử"))
        self.case.sudo().candidate_hours = 2.0
        self.assertEqual(self.case.captain_hours, 3.0)
        self._refused(self._create, self.captain, CAPTAIN_OT, self._args(2), status=400)

    def test_overtime_that_grew_after_the_card_needs_a_reason(self):
        proposal = self._create(self.captain, CAPTAIN_OT, self._args(2))
        self.case.sudo().candidate_hours = 3.0
        self._claim(self.captain, proposal)
        self._refused(self._execute, self.captain, proposal, status=400)
        self.assertFalse(self.case.decision_ids)

    def test_hr_review(self):
        self._write(self.captain, CAPTAIN_OT, self._args(2))
        self.case.sudo().state = "pending_hr_review"
        for args in (self._args(1.5), self._args(2, discrepancy=True)):
            self._refused(self._create, self.officer, HR_OT, args, status=400)
            with self.assertRaises(UserError):
                self.shift.with_user(self.officer).action_hr_overtime(
                    args["hours"], "", discrepancy=args.get("discrepancy", False)
                )
        self._write(self.officer, HR_OT, self._args(2))
        decision = self.case.decision_ids.filtered(lambda item: item.decision_type == "hr_review")
        self.assertEqual((decision.user_id, decision.hours_after), (self.officer, 2.0))
        self.assertFalse(decision.reason)
