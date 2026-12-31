# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    ACTION_METHODS,
    BridgeHttpError,
)

CAPTAIN = "hr_attendance_portal.group_hr_attendance_site_captain"
OFFICER = "hr_attendance.group_hr_attendance_officer"


class ProposalCase(TransactionCase):
    """One yard with a captain, HR users and one employee; another yard next to it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            "attendance_standard_hours": 8.0,
            "attendance_overtime_cap_hours": 4.0,
            "attendance_captain_edit_days": 5,
        })
        cls.yard = cls._yard("Proposal Yard", 10.8231)
        cls.other_yard = cls._yard("Proposal Other Yard", 10.9)
        cls.employee = cls.env["hr.employee"].create({
            "name": "Proposal Employee",
            "emp_code": "KV-PROP-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.captain = cls._user("captain", CAPTAIN, cls.yard)
        cls.same_yard_captain = cls._user("captain2", CAPTAIN, cls.yard)
        cls.other_captain = cls._user("captain3", CAPTAIN, cls.other_yard)
        cls.officer = cls._user("officer", f"{OFFICER},hr.group_hr_user", cls.yard)
        # An attendance officer sees the people they manage; a manager sees everyone.
        cls.employee.attendance_manager_id = cls.officer
        cls.contract_manager = cls._user(
            "contracts", "hr_attendance.group_hr_attendance_manager,hr.group_hr_manager", cls.yard
        )
        # May edit KPI records in Odoo, but has no attendance role for the bridge.
        cls.hr_only = cls._user("hr_only", "hr.group_hr_user", cls.yard)
        cls.today = cls.env["hr.attendance"]._local_day(fields.Datetime.now())

    @classmethod
    def _yard(cls, name, latitude):
        location = cls.env["hr.attendance.location"].create({
            "name": f"{name} Office",
            "latitude": latitude,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        return cls.env["hr.department"].create({
            "name": name,
            "company_id": cls.company.id,
            "attendance_location_id": location.id,
        })

    @classmethod
    def _user(cls, login, groups, department):
        user = new_test_user(cls.env, login=f"proposal_{login}", groups=groups)
        user.hr_authorized_department_ids = department
        return user

    def _shift(self, hours=8, open_shift=False):
        end = fields.Datetime.now().replace(microsecond=0) - timedelta(minutes=5)
        shift = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": end - timedelta(hours=hours),
            "in_department_id": self.yard.id,
            "out_department_id": self.yard.id,
            "in_location_id": self.yard.attendance_location_id.id,
            "out_location_id": self.yard.attendance_location_id.id,
        })
        if not open_shift:
            shift.with_context(attendance_original_punch=True).write({"check_out": end})
        return shift

    def _bridge(self, user):
        return self.env["hr.attendance.bridge"].with_user(user)

    def _on(self, shift, **extra):
        """Arguments that name this shift the way the agent does."""
        day = self.env["hr.attendance"]._local_day(shift.check_in)
        return {
            "emp_code": self.employee.emp_code,
            "date": fields.Date.to_string(day),
            "reason": "lý do thử",
            **extra,
        }

    def _create(self, user, action, args):
        result = self._bridge(user).create_proposal({
            "action_type": action,
            "summary": "Đề xuất thử",
            "arguments": args,
        })
        self.assertEqual((result["action_type"], result["status"]), (action, "pending"))
        return self.env["hr.attendance.bridge.proposal"].browse(int(result["id"]))

    def _claim(self, user, proposal, key="key"):
        return self._bridge(user).claim_proposal(proposal.id, {"idempotency_key": key})

    def _execute(self, user, proposal, key="key"):
        return self._bridge(user).execute_proposal(proposal.id, {"idempotency_key": key})

    def _write(self, user, action, args):
        """Create, claim and execute, as the agent does after a confirmation."""
        proposal = self._create(user, action, args)
        method = ACTION_METHODS[action]
        self.assertEqual(
            self._claim(user, proposal), {"status": "processing", "method": method}
        )
        self.assertEqual(
            self._execute(user, proposal), {"status": "confirmed", "method": method}
        )
        proposal.invalidate_recordset()
        self.assertEqual(proposal.state, "confirmed")
        return proposal

    def _refused(self, call, *args, status=None, text=None):
        # Not assertRaises: it rolls back, and would hide a write made before the error.
        try:
            call(*args)
        except BridgeHttpError as exc:
            if status:
                self.assertEqual(exc.status, status, exc.message)
            if text:
                self.assertIn(text, exc.message)
            self.env.invalidate_all()
            return exc
        self.fail(f"{call.__name__}{args} was not refused")

    def _refused_on_execute(self, user, action, args, status=403):
        """Creating the proposal is allowed, writing is not."""
        proposal = self._create(user, action, args)
        self._claim(user, proposal)
        self._refused(self._execute, user, proposal, status=status)
        self.assertEqual(proposal.state, "pending")
        self.assertFalse(proposal.confirmed_at)


@tagged("post_install", "-at_install")
class TestProposalOwnership(ProposalCase):
    def setUp(self):
        super().setUp()
        self.shift = self._shift()
        self.proposal = self._create(self.captain, "attendance.deny", self._on(self.shift))
        # All of them may decide this shift themselves, so only ownership stops them.
        self.others = self.same_yard_captain | self.officer | self.contract_manager

    def _assert_untouched(self, state):
        self.env.invalidate_all()
        self.assertEqual(self.proposal.state, state)
        self.assertEqual(self.proposal.user_id, self.captain)
        self.assertNotEqual(self.shift.session_state, "denied")

    def test_another_user_cannot_claim(self):
        for user in self.others:
            self._refused(self._claim, user, self.proposal, status=400, text="Unknown proposal")
        self._assert_untouched("pending")
        self.assertFalse(self.proposal.claim_key)

    def test_another_user_cannot_execute(self):
        self._claim(self.captain, self.proposal)
        for user in self.others:
            # Even with the right key.
            self._refused(self._execute, user, self.proposal, status=400, text="Unknown proposal")
        self._assert_untouched("processing")
        self._execute(self.captain, self.proposal)
        self.assertEqual(self.shift.session_state, "denied")

    def test_another_user_cannot_dismiss(self):
        for user in self.others:
            self._refused(
                self._bridge(user).dismiss_proposal, self.proposal.id, {},
                status=400, text="Unknown proposal",
            )
        self._assert_untouched("pending")

    def test_another_user_cannot_read_the_proposal(self):
        for user in self.others:
            self.assertFalse(
                self.env["hr.attendance.bridge.proposal"]
                .with_user(user)
                .search([("id", "=", self.proposal.id)])
            )


@tagged("post_install", "-at_install")
class TestProposalReplay(ProposalCase):
    def setUp(self):
        super().setUp()
        self.args = {
            "emp_code": self.employee.emp_code,
            "yard": self.yard.name,
            "date": fields.Date.to_string(self.today),
            "allowance_type": "co",
        }

    def test_confirmed_proposal_does_not_run_again(self):
        proposal = self._write(self.captain, "attendance.allowance_set", self.args)
        allowance = self.env["hr.attendance.daily.allowance"].search(
            [("employee_id", "=", self.employee.id)]
        )
        # Somebody changes it afterwards. A second run would set it back.
        allowance.allowance_type = "gate_in"
        self._refused(self._execute, self.captain, proposal, "other key", status=400)
        self._refused(self._claim, self.captain, proposal, "other key", status=400)
        self._refused(self._claim, self.captain, proposal, status=400)
        self._refused(self._bridge(self.captain).dismiss_proposal, proposal.id, {}, status=400)
        # The same key is a retry of a lost answer: same answer, no second write.
        self.assertEqual(self._execute(self.captain, proposal)["status"], "confirmed")
        self.env.invalidate_all()
        self.assertEqual(allowance.allowance_type, "gate_in")
        self.assertEqual(proposal.state, "confirmed")

    def test_execute_needs_the_claim_and_its_key(self):
        proposal = self._create(self.captain, "attendance.allowance_set", self.args)
        self._refused(self._execute, self.captain, proposal, status=400, text="not been claimed")
        self._claim(self.captain, proposal)
        self.assertEqual(self._claim(self.captain, proposal)["status"], "processing")
        self._refused(self._claim, self.captain, proposal, "other key", status=400)
        self._refused(self._execute, self.captain, proposal, "other key", status=400)
        self.assertEqual(proposal.state, "processing")
        self.assertFalse(self.env["hr.attendance.daily.allowance"].search_count(
            [("employee_id", "=", self.employee.id)]
        ))

    def test_dismissed_or_expired_proposal_does_not_run(self):
        dismissed = self._create(self.captain, "attendance.allowance_set", self.args)
        self._bridge(self.captain).dismiss_proposal(dismissed.id, {})
        self._refused(self._claim, self.captain, dismissed, status=400)
        self._refused(self._execute, self.captain, dismissed, status=400)
        expired = self._create(self.captain, "attendance.allowance_set", self.args)
        self._claim(self.captain, expired)
        expired.expires_at = fields.Datetime.now() - timedelta(minutes=1)
        self.env.flush_all()
        self._refused(self._execute, self.captain, expired, status=409)
        self.assertEqual(expired.state, "expired")
        self.assertFalse(self.env["hr.attendance.daily.allowance"].search_count(
            [("employee_id", "=", self.employee.id)]
        ))


@tagged("post_install", "-at_install")
class TestProposalWrites(ProposalCase):
    """Each write action: who may do it, who may not, and what it changes."""

    def test_every_action_has_a_test(self):
        missing = [
            action for action in ACTION_METHODS
            if not hasattr(self, f"test_write_{action.replace('.', '_')}")
        ]
        self.assertFalse(missing, "add a test_write_... method for these actions")

    # -- shifts ---------------------------------------------------------
    def _stranger_refused(self, action, args):
        """A captain of another yard cannot even prepare the change."""
        self._refused(self._create, self.other_captain, action, args)
        self.assertFalse(self.env["hr.attendance.bridge.proposal"].search_count(
            [("user_id", "=", self.other_captain.id)]
        ))

    def test_write_attendance_set_recognized_hours(self):
        shift = self._shift()
        args = self._on(shift, hours=6)
        self._stranger_refused("attendance.set_recognized_hours", args)
        self._write(self.captain, "attendance.set_recognized_hours", args)
        self.assertAlmostEqual(shift.payroll_regular_hours, 6.0, places=4)

    def test_write_attendance_captain_overtime(self):
        shift = self._shift(hours=10)
        self.assertEqual(shift.overtime_state, "pending_captain")
        args = self._on(shift, hours=1.5)
        self._stranger_refused("attendance.captain_overtime", args)
        self._write(self.captain, "attendance.captain_overtime", args)
        self.assertEqual(shift.overtime_state, "captain_reviewed")
        self.assertAlmostEqual(shift.payroll_overtime_hours, 1.5, places=4)
        self.assertEqual(shift.overtime_case_ids.captain_user_id, self.captain)
        self._refused(
            self._create, self.captain, "attendance.captain_overtime",
            self._on(shift, hours=5), status=400,
        )
        self._write(
            self.captain, "attendance.captain_overtime", self._on(shift, hours=1.5, rejected=True)
        )
        self.assertAlmostEqual(shift.payroll_overtime_hours, 0.0, places=4)
        self.assertEqual(
            self.env["hr.attendance.overtime.decision"].search(
                [("attendance_id", "=", shift.id)], order="id"
            ).mapped("decision_type"),
            ["captain_approve", "captain_reject"],
        )

    def _wait_for_hr(self, shift):
        shift.overtime_case_ids.sudo().state = "pending_hr_review"
        shift._apply_session_vals({
            "overtime_state": "pending_hr_review", "payroll_overtime_hours": 0.0,
        })

    def test_write_attendance_hr_overtime(self):
        shift = self._shift(hours=10)
        self._write(self.captain, "attendance.captain_overtime", self._on(shift, hours=2))
        args = self._on(shift, hours=1, note="HR xem lại")
        self._refused(self._create, self.captain, "attendance.hr_overtime", args, status=403)
        # The captain's decision is final.
        self._refused_on_execute(self.officer, "attendance.hr_overtime", args, status=400)
        self.assertAlmostEqual(shift.payroll_overtime_hours, 2.0, places=4)
        # Only cases still waiting for HR from before that rule can be reviewed.
        self._wait_for_hr(shift)
        self._write(self.officer, "attendance.hr_overtime", args)
        self.assertAlmostEqual(shift.payroll_overtime_hours, 1.0, places=4)
        self.assertEqual(shift.overtime_state, "captain_reviewed")
        self.assertEqual(shift.overtime_case_ids.hr_user_id, self.officer)
        self._wait_for_hr(shift)
        self._write(
            self.officer, "attendance.hr_overtime",
            self._on(shift, hours=1, note="lệch", discrepancy=True),
        )
        self.assertEqual(shift.overtime_state, "hr_discrepancy")
        self.assertAlmostEqual(shift.payroll_overtime_hours, 0.0, places=4)

    def test_write_attendance_deny(self):
        shift = self._shift()
        self._stranger_refused("attendance.deny", self._on(shift))
        self._write(self.captain, "attendance.deny", self._on(shift))
        self.assertEqual(shift.session_state, "denied")
        self.assertAlmostEqual(shift.payroll_regular_hours, 0.0, places=4)

    def test_write_attendance_undo_deny(self):
        shift = self._shift()
        args = self._on(shift, hours=7)
        self._refused(self._create, self.captain, "attendance.undo_deny", args, status=400)
        self._write(self.captain, "attendance.deny", self._on(shift))
        self._stranger_refused("attendance.undo_deny", args)
        # Only the captain who denied it may undo it.
        self._refused_on_execute(self.same_yard_captain, "attendance.undo_deny", args)
        self.assertEqual(shift.session_state, "denied")
        self._write(self.captain, "attendance.undo_deny", args)
        self.assertNotEqual(shift.session_state, "denied")
        self.assertAlmostEqual(shift.payroll_regular_hours, 7.0, places=4)

    def test_write_attendance_restore(self):
        shift = self._shift()
        self._write(self.captain, "attendance.deny", self._on(shift))
        args = self._on(shift, hours=8)
        self._refused(self._create, self.captain, "attendance.restore", args, status=403)
        self._write(self.officer, "attendance.restore", args)
        self.assertNotEqual(shift.session_state, "denied")
        self.assertAlmostEqual(shift.payroll_regular_hours, 8.0, places=4)

    def test_write_attendance_confirm_checkout(self):
        shift = self._shift(open_shift=True)
        check_out = shift.check_in + timedelta(hours=7)
        args = self._on(shift, check_out=fields.Datetime.to_string(check_out) + "Z")
        self._stranger_refused("attendance.confirm_checkout", args)
        self._write(self.captain, "attendance.confirm_checkout", args)
        self.assertEqual(shift.effective_check_out or shift.check_out, check_out)
        self.assertAlmostEqual(shift.payroll_regular_hours, 7.0, places=4)

    def test_write_attendance_correct_boundary(self):
        shift = self._shift()
        original = shift.check_in
        proposed = original + timedelta(hours=1)
        args = self._on(
            shift, correction_type="check_in", proposed=fields.Datetime.to_string(proposed) + "Z"
        )
        self._stranger_refused("attendance.correct_boundary", args)
        self._write(self.captain, "attendance.correct_boundary", args)
        self.assertEqual(shift.effective_check_in, proposed)
        self.assertEqual(shift.check_in, original, "the original punch stays")
        self.assertEqual(shift.correction_ids.requester_id, self.captain)
        self.assertAlmostEqual(shift.payroll_regular_hours, 7.0, places=4)

    # -- off-system close and allowance ---------------------------------
    def test_write_attendance_offsystem_close(self):
        day = self.today - timedelta(days=2)
        args = {
            "emp_code": self.employee.emp_code,
            "yard": self.yard.name,
            "reason": "quên chấm công",
            "check_in": f"{day} 08:00:00",
            "check_out": f"{day} 17:00:00",
        }
        self._stranger_refused("attendance.offsystem_close", args)
        self._write(self.captain, "attendance.offsystem_close", args)
        close = self.env["hr.attendance.offsystem.close"].search(
            [("employee_id", "=", self.employee.id)]
        )
        self.assertEqual(len(close), 1)
        self.assertEqual(close.department_id, self.yard)
        self.assertEqual(close.create_uid, self.captain)

    def test_write_attendance_allowance_set(self):
        args = {
            "emp_code": self.employee.emp_code,
            "yard": self.yard.name,
            "date": fields.Date.to_string(self.today),
            "allowance_type": "co",
        }
        self._stranger_refused("attendance.allowance_set", args)
        self._write(self.captain, "attendance.allowance_set", args)
        allowance = self.env["hr.attendance.daily.allowance"].search(
            [("employee_id", "=", self.employee.id)]
        )
        self.assertEqual(
            (allowance.department_id, allowance.date, allowance.allowance_type),
            (self.yard, self.today, "co"),
        )
        # One allowance per person, yard and day: a second one replaces the first.
        self._write(
            self.captain, "attendance.allowance_set", {**args, "allowance_type": "gate_out"}
        )
        self.env.invalidate_all()
        self.assertEqual(allowance.allowance_type, "gate_out")
        self.assertEqual(
            self.env["hr.attendance.daily.allowance"].search(
                [("employee_id", "=", self.employee.id)]
            ),
            allowance,
        )

    # -- KPI ------------------------------------------------------------
    def _kpi_sheet(self):
        return self.env["hr.kpi.monthly.sheet"].create({
            "department_id": self.yard.id,
            "month_date": self.today.replace(day=1),
        })

    def test_write_kpi_score_set(self):
        sheet = self._kpi_sheet()
        args = {
            "emp_code": self.employee.emp_code,
            "yard": self.yard.name,
            "date": fields.Date.to_string(self.today),
            "criterion": "A_SAFETY",
            "deduction_percent": 20,
            "note": "mất thẻ xe",
        }
        # Without a yard nothing but the KPI permission stops this user.
        for refused_args in (args, {key: args[key] for key in args if key != "yard"}):
            self._refused(
                self._create, self.hr_only, "kpi.score_set", refused_args,
                status=403, text="quyền xem KPI",
            )
        self._stranger_refused("kpi.score_set", args)
        self._write(self.captain, "kpi.score_set", args)
        line = self.env["hr.kpi.daily.line"].search(
            [("sheet_id", "=", sheet.id), ("is_fail", "=", True)]
        )
        self.assertEqual(line.employee_id, self.employee)
        self.assertEqual(line.date, self.today)
        self.assertEqual(line.criterion_id.code, "A_SAFETY")
        self.assertAlmostEqual(line.deduction_percent, 20.0, places=4)
        self.assertEqual(line.note, "mất thẻ xe")

    def test_write_kpi_lock(self):
        sheet = self._kpi_sheet()
        args = {"yard": self.yard.name, "month": self.today.strftime("%Y-%m")}
        self._refused(
            self._create, self.hr_only, "kpi.lock", args, status=403, text="quyền xem KPI"
        )
        self._stranger_refused("kpi.lock", args)
        self._refused_on_execute(self.captain, "kpi.lock", args)
        self.assertEqual(sheet.state, "draft")
        self._write(self.officer, "kpi.lock", args)
        self.assertEqual(sheet.state, "locked")
        self._refused(self._create, self.officer, "kpi.lock", args, status=400)

    # -- contracts ------------------------------------------------------
    def _contract(self):
        version = self.employee.version_id
        version.with_context(kv_skip_contract_number=True).write({
            "contract_date_start": self.today - timedelta(days=30),
            "name": False,
        })
        self.assertFalse(version.name)
        return version

    def test_write_contract_assign_number(self):
        version = self._contract()
        start = version.contract_date_start
        args = {"emp_code": self.employee.emp_code}
        for user in (self.captain, self.officer, self.hr_only):
            self._refused(self._create, user, "contract.assign_number", args, status=403)
        self._write(self.contract_manager, "contract.assign_number", args)
        self.assertRegex(version.name or "", r"^HD\.\d{4}\.\d+$")
        self.assertEqual(version.contract_date_start, start)

    def test_write_contract_remove(self):
        version = self._contract()
        version.action_kv_assign_contract_number()
        args = {"emp_code": self.employee.emp_code}
        for user in (self.captain, self.officer, self.hr_only):
            self._refused(self._create, user, "contract.remove", args, status=403)
        self.assertTrue(version.name)
        self._write(self.contract_manager, "contract.remove", args)
        self.assertFalse(version.name)
        self.assertFalse(version.contract_date_start)

    # -- rights lost between the proposal and the confirmation ----------
    def test_rights_are_checked_again_on_execute(self):
        shift = self._shift(hours=10)
        day = fields.Date.to_string(self.today)
        self._kpi_sheet()
        person = {"emp_code": self.employee.emp_code, "yard": self.yard.name}
        proposals = [
            self._create(self.captain, action, args)
            for action, args in (
                ("attendance.set_recognized_hours", self._on(
                    shift, hours=6, allow_lower_overtime=True)),
                ("attendance.captain_overtime", self._on(shift, hours=1)),
                ("attendance.deny", self._on(shift)),
                ("attendance.confirm_checkout", self._on(
                    shift, check_out=fields.Datetime.to_string(shift.check_out) + "Z")),
                ("attendance.correct_boundary", self._on(
                    shift, correction_type="check_out",
                    proposed=fields.Datetime.to_string(shift.check_out) + "Z")),
                ("attendance.allowance_set", {**person, "date": day, "allowance_type": "co"}),
                ("kpi.score_set", {**person, "date": day, "criterion": "D_LATE"}),
            )
        ]
        before = shift.read(["session_state", "overtime_state", "payroll_regular_hours"])
        self.captain.hr_authorized_department_ids = self.other_yard
        for proposal in proposals:
            with self.subTest(action=proposal.action_type):
                self._claim(self.captain, proposal)
                self._refused(self._execute, self.captain, proposal)
                self.assertEqual(proposal.state, "pending")
        self.assertEqual(
            shift.read(["session_state", "overtime_state", "payroll_regular_hours"]), before
        )
        self.assertFalse(shift.correction_ids)
        self.assertFalse(self.env["hr.attendance.daily.allowance"].search_count(
            [("employee_id", "=", self.employee.id)]
        ))
        self.assertFalse(self.env["hr.kpi.daily.line"].search_count(
            [("employee_id", "=", self.employee.id), ("is_fail", "=", True)]
        ))
