# -*- coding: utf-8 -*-

import json
import logging
import socket
import threading
import time as clock_time
from datetime import datetime, time, timedelta
from functools import partial
from unittest.mock import patch

import psycopg2
import pytz

from odoo import SUPERUSER_ID, api, fields
from odoo.service.model import retrying
from odoo.sql_db import db_connect
from odoo.tests.common import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.misc import OrderedSet

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    PORTAL_TZ,
    BridgeHttpError,
)

from .test_proposal_access import SECRET, sign
from .test_proposal_writes import ProposalCase

_logger = logging.getLogger(__name__)

SET_HOURS = "attendance.set_recognized_hours"
CAPTAIN_OT = "attendance.captain_overtime"
CORRECT = "attendance.correct_boundary"
DENY = "attendance.deny"
LOWERED = "overtime_would_decrease"


class OvertimeCase(ProposalCase):
    """Shifts at fixed hours two days ago, so no test depends on the time of day."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.day = cls.today - timedelta(days=2)

    def _utc(self, clock, plus=0):
        local = datetime.combine(self.day + timedelta(days=plus), time(*clock))
        return PORTAL_TZ.localize(local).astimezone(pytz.UTC).replace(tzinfo=None)

    def _worked(self, start, end, employee=None, yard=None):
        employee = employee or self.employee
        yard = yard or self.yard
        shift = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": self._utc(start),
            "in_department_id": yard.id,
            "out_department_id": yard.id,
            "in_location_id": yard.attendance_location_id.id,
            "out_location_id": yard.attendance_location_id.id,
        })
        shift.with_context(attendance_original_punch=True).write({"check_out": self._utc(end)})
        return shift

    def _pending(self, **kwargs):
        """8 regular hours and 3.5 hours of overtime waiting for the captain."""
        shift = self._worked((7, 0), (18, 30), **kwargs)
        self.assertEqual(shift.overtime_state, "pending_captain")
        return shift

    def _approved(self, **kwargs):
        shift = self._pending(**kwargs)
        shift.with_user(self.officer).action_captain_overtime(3.5, "duyệt thử")
        self.assertEqual(self._hours(shift), (8.0, 3.5))
        return shift

    def _day_pair(self, yard=None):
        """A morning shift that uses the 8 regular hours, then 2 approved hours of overtime."""
        first = self._worked((7, 0), (15, 0))
        second = self._worked((15, 30), (17, 30), yard=yard)
        second.with_user(self.officer).action_captain_overtime(2, "duyệt thử")
        self.assertEqual(self._hours(first), (8.0, 0.0))
        self.assertEqual(self._hours(second), (0.0, 2.0))
        return first, second

    def _on(self, shift, **extra):
        # The day may hold several shifts, so name the one that is meant.
        return super()._on(shift, **{
            "attendance_id": shift.id, "emp_code": shift.employee_id.emp_code, **extra,
        })

    def _clock(self, clock):
        return fields.Datetime.to_string(self._utc(clock)) + "Z"

    def _preview(self, user, action, args):
        result = self._bridge(user).preview_proposal({"action_type": action, "arguments": args})
        json.dumps(result)
        return result

    def _totals(self, shift):
        self.env.invalidate_all()
        return self.env["hr.attendance.bridge"]._hour_totals(shift)

    def _guard_refuses(self, call, *args):
        exc = self._refused(call, *args, status=400)
        self.assertEqual(exc.code, LOWERED, exc.message)
        self.assertTrue(exc.extra["items"])
        json.dumps(exc.extra)
        return exc

    def _hours(self, shift):
        self.env.invalidate_all()
        return shift.payroll_regular_hours, shift.payroll_overtime_hours


@tagged("post_install", "-at_install")
class TestOvertimeReproduction(OvertimeCase):
    """What the agent did: recognized_hours + 0.5, taken for the whole shift."""

    def _add_half_an_hour(self, shift):
        detail = self._bridge(self.captain).lookup_shift_detail(self._on(shift))["detail"]
        self.assertAlmostEqual(detail["recognized_hours"], 8.0, places=4)
        args = self._on(shift, hours=detail["recognized_hours"] + 0.5)
        try:
            proposal = self._create(self.captain, SET_HOURS, args)
            self._claim(self.captain, proposal)
            self._execute(self.captain, proposal)
        except BridgeHttpError:
            pass  # a refusal is fine, losing overtime is not

    def test_approved_overtime_is_not_erased(self):
        shift = self._approved()
        self._add_half_an_hour(shift)
        self.assertEqual(self._hours(shift), (8.0, 3.5))

    def test_pending_overtime_is_not_erased(self):
        shift = self._pending()
        self._add_half_an_hour(shift)
        self.env.invalidate_all()
        self.assertEqual(shift.overtime_state, "pending_captain")
        self.assertAlmostEqual(shift.overtime_candidate_hours, 3.5, places=4)


@tagged("post_install", "-at_install")
class TestHourTotals(OvertimeCase):
    def _detail(self, shift):
        self.env.invalidate_all()
        return self._bridge(self.captain).lookup_shift_detail(self._on(shift))["detail"]

    def _check(self, shift, regular, pending, approved, status):
        self.assertEqual(self._detail(shift)["hour_totals"], {
            "regular_hours": regular,
            "overtime_pending_hours": pending,
            "overtime_approved_hours": approved,
            "overtime_status": status,
            "total_hours": regular + pending + approved,
        })

    def test_each_overtime_state(self):
        shift = self._pending()
        self._check(shift, 8.0, 3.5, 0.0, "pending")
        old = {key: value for key, value in self._detail(shift).items() if key != "hour_totals"}
        self.assertEqual((old["recognized_hours"], old["overtime_hours"]), (8.0, 0.0))
        shift.with_user(self.captain).action_captain_overtime(2.5, "duyệt thử")
        self._check(shift, 8.0, 0.0, 2.5, "approved")
        self.assertEqual(self._detail(shift)["recognized_hours"], 8.0)
        # Older cases that still wait for HR.
        shift.overtime_case_ids.sudo().state = "pending_hr_review"
        shift._apply_session_vals({
            "overtime_state": "pending_hr_review", "payroll_overtime_hours": 0.0,
        })
        self._check(shift, 8.0, 2.5, 0.0, "pending")
        shift.with_user(self.officer).action_hr_overtime(1, "lệch", discrepancy=True)
        self.assertEqual(shift.overtime_state, "hr_discrepancy")
        self._check(shift, 8.0, 2.5, 0.0, "pending")
        shift.with_user(self.officer).action_hr_overtime(2, "đã rõ")
        self._check(shift, 8.0, 0.0, 2.0, "approved")
        shift.with_user(self.officer).action_close_session()
        self._check(shift, 8.0, 0.0, 2.0, "approved")

    def test_denied_shift_has_no_hours(self):
        shift = self._approved()
        shift.with_user(self.captain).action_deny_session("sai ca")
        self._check(shift, 0.0, 0.0, 0.0, "none")

    def test_yard_queue_has_the_totals(self):
        shift = self._pending()
        rows = self._bridge(self.captain).lookup_yard_queue(
            {"yard": self.yard.name, "date": fields.Date.to_string(self.day), "filter": "all"}
        )["shifts"]
        self.assertEqual([row["attendance_id"] for row in rows], [shift.id])
        self.assertEqual(rows[0]["hour_totals"]["total_hours"], 11.5)


@tagged("post_install", "-at_install")
class TestOvertimeGuard(OvertimeCase):
    def test_refused_without_the_flag(self):
        shift = self._approved()
        exc = self._guard_refuses(
            self._create, self.captain, SET_HOURS, self._on(shift, hours=8.5)
        )
        self.assertIn("đã duyệt", exc.message)
        self.assertIn("tổng 11,5 giờ", exc.message)
        item = exc.extra["items"][0]
        self.assertEqual(item["before"]["overtime_approved_hours"], 3.5)
        self.assertEqual(item["after"]["overtime_approved_hours"], 0.5)
        self.assertFalse(self.env["hr.attendance.bridge.proposal"].search_count(
            [("user_id", "=", self.captain.id)]
        ))
        self.assertEqual(self._hours(shift), (8.0, 3.5))

    def test_right_total_keeps_overtime(self):
        shift = self._approved()
        self._write(self.captain, SET_HOURS, self._on(shift, hours=12))
        self.assertEqual(self._hours(shift), (8.0, 4.0))

    def test_flag_lowers_overtime(self):
        shift = self._approved()
        self._write(
            self.captain, SET_HOURS, self._on(shift, hours=8.5, allow_lower_overtime=True)
        )
        self.assertEqual(self._hours(shift), (8.0, 0.5))

    def test_flag_must_be_a_boolean_beside_the_hours(self):
        shift = self._approved()
        for value in ("true", 1):
            exc = self._refused(
                self._create, self.captain, SET_HOURS,
                self._on(shift, hours=8.5, allow_lower_overtime=value), status=400,
            )
            self.assertEqual(exc.code, "invalid_input")
        exc = self._refused(
            self._create, self.captain, SET_HOURS,
            {"allow_lower_overtime": True, "items": [self._on(shift, hours=8.5)]}, status=400,
        )
        self.assertEqual(exc.code, "invalid_input")

    def test_by_hand_in_odoo_still_lowers(self):
        shift = self._approved()
        shift.with_user(self.captain).action_set_recognized_hours(8.5, "sửa tay")
        self.assertEqual(self._hours(shift), (8.0, 0.5))

    def test_overtime_at_the_moment_of_the_write_counts(self):
        shift = self._worked((7, 0), (15, 0))
        proposal = self._create(self.captain, SET_HOURS, self._on(shift, hours=9))
        shift.with_user(self.officer).action_set_recognized_hours(11.5, "sửa tay")
        self._claim(self.captain, proposal)
        self._guard_refuses(self._execute, self.captain, proposal)
        self.assertEqual(self._hours(shift), (8.0, 3.5))
        self.assertEqual(proposal.state, "pending")

    def test_flag_covers_only_the_overtime_that_was_shown(self):
        shift = self._approved()
        proposal = self._create(
            self.captain, SET_HOURS, self._on(shift, hours=8.5, allow_lower_overtime=True)
        )
        shift.with_user(self.officer).action_set_recognized_hours(12, "sửa tay")
        self._claim(self.captain, proposal)
        self._guard_refuses(self._execute, self.captain, proposal)
        self.assertEqual(self._hours(shift), (8.0, 4.0))

    def test_proposal_saved_before_the_guard_existed(self):
        shift = self._approved()
        proposal = self._create(
            self.captain, SET_HOURS, self._on(shift, hours=8.5, allow_lower_overtime=True)
        )
        args = proposal.get_arguments()
        del args["allow_lower_overtime"], args["overtime_seen"]
        proposal.sudo().arguments_json = json.dumps(args)
        self._claim(self.captain, proposal)
        self._guard_refuses(self._execute, self.captain, proposal)
        self.assertEqual(self._hours(shift), (8.0, 3.5))

    def test_overtime_decisions(self):
        """Pending overtime may be decided without the flag, approved overtime not lowered."""
        shift = self._pending()
        self._guard_refuses(
            self._create, self.captain, CAPTAIN_OT, self._on(shift, hours=0)
        )
        self._write(self.captain, CAPTAIN_OT, self._on(shift, hours=3))
        self.assertEqual(self._hours(shift), (8.0, 3.0))
        self._guard_refuses(self._create, self.captain, CAPTAIN_OT, self._on(shift, hours=2))
        self._write(self.captain, CAPTAIN_OT, self._on(shift, hours=3.5))
        self._write(
            self.captain, CAPTAIN_OT, self._on(shift, hours=2, allow_lower_overtime=True)
        )
        self.assertEqual(self._hours(shift), (8.0, 2.0))
        self._write(self.captain, CAPTAIN_OT, self._on(shift, hours=0, rejected=True))
        self.assertEqual(self._hours(shift), (8.0, 0.0))

    def test_deny_needs_no_flag(self):
        shift = self._approved()
        self._write(self.captain, DENY, self._on(shift))
        self.assertEqual(shift.session_state, "denied")

    def test_total_that_moves_overtime_into_regular_hours(self):
        """A right total can still lose overtime: the split uses the full standard."""
        self._worked((7, 0), (14, 0))
        second = self._worked((14, 10), (17, 40))
        self.assertEqual(self._totals(second), {
            "regular_hours": 1.0,
            "overtime_pending_hours": 2.5,
            "overtime_approved_hours": 0.0,
            "overtime_status": "pending",
            "total_hours": 3.5,
        })
        exc = self._guard_refuses(
            self._create, self.captain, SET_HOURS, self._on(second, hours=4)
        )
        after = exc.extra["items"][0]["after"]
        self.assertEqual((after["regular_hours"], after["total_hours"]), (4.0, 4.0))

    # -- the other shifts of the day ------------------------------------
    def test_overtime_of_another_shift(self):
        first, second = self._day_pair()
        for action, extra in ((SET_HOURS, {"hours": 6}), (DENY, {})):
            with self.subTest(action=action):
                args = self._on(first, **extra)
                exc = self._guard_refuses(self._create, self.captain, action, args)
                other = exc.extra["items"][0]["other_shifts"][0]
                self.assertEqual(other["attendance_id"], second.id)
                self.assertEqual(other["before"]["overtime_approved_hours"], 2.0)
                self.assertEqual(other["after"]["overtime_approved_hours"], 0.0)
        self._write(
            self.captain, SET_HOURS, self._on(first, hours=6, allow_lower_overtime=True)
        )
        self.assertEqual(self._hours(second), (2.0, 0.0))

    def test_pending_overtime_of_another_shift(self):
        first = self._worked((7, 0), (15, 0))
        second = self._worked((15, 30), (17, 30))
        self.assertEqual(second.overtime_state, "pending_captain")
        exc = self._guard_refuses(
            self._create, self.captain, SET_HOURS, self._on(first, hours=7)
        )
        other = exc.extra["items"][0]["other_shifts"][0]
        self.assertEqual(other["after"]["overtime_pending_hours"], 1.0)

    def test_overtime_of_a_shift_the_user_may_not_read(self):
        # Works at another yard and only helped out here in the morning.
        self.employee.department_id = self.other_yard
        self.officer.hr_authorized_department_ids |= self.other_yard
        first, second = self._day_pair(yard=self.other_yard)
        Attendance = self.env["hr.attendance"].with_user(self.captain)
        self.assertFalse(Attendance.search([("id", "=", second.id)]))
        answers = []
        for hours in (7.5, 7, 6, 5):
            with self.subTest(hours=hours):
                args = self._on(first, hours=hours)
                result = self._preview(self.captain, SET_HOURS, args)
                item = result["items"][0]
                self.assertIs(item["hidden_overtime_loss"], True)
                self.assertTrue(item["lowers_overtime"])
                # The flag cannot permit this, so do not ask for it.
                self.assertFalse(item["needs_allow_lower_overtime"])
                self.assertFalse(result["needs_allow_lower_overtime"])
                self.assertEqual(item["other_shifts"], [])
                del item["after"]  # the hours typed by the user
                answers.append(json.dumps(result, ensure_ascii=False))
                for flag in ({}, {"allow_lower_overtime": True}):
                    exc = self._guard_refuses(
                        self._create, self.captain, SET_HOURS, {**args, **flag}
                    )
                    for refused in exc.extra["items"]:
                        del refused["after"]
                    answers.append(exc.message + json.dumps(exc.extra, ensure_ascii=False))
                    self.assertIn("nhân sự", exc.message)
                    self.assertNotIn(self.other_yard.name, answers[-1])
                    self.assertNotIn("15:30", answers[-1])
        # Whatever is tried, the answers do not change, so there is nothing to compare.
        self.assertEqual(len(set(answers)), 2, set(answers))
        self.assertEqual(self._hours(second), (0.0, 2.0))

    def _hidden(self, start, end, approve=None):
        """A shift the captain may not read: another yard, a person from there."""
        self.employee.department_id = self.other_yard
        self.officer.hr_authorized_department_ids |= self.other_yard
        shift = self._worked(start, end, yard=self.other_yard)
        if approve is not None:
            shift.with_user(self.officer).action_captain_overtime(approve, "duyệt thử")
        Attendance = self.env["hr.attendance"].with_user(self.captain)
        self.assertFalse(Attendance.search([("id", "=", shift.id)]))
        return shift

    def test_answer_about_a_hidden_shift_does_not_depend_on_the_hours(self):
        """Trying values must not show how much of its overtime was approved."""
        first = self._worked((7, 0), (15, 0))
        hidden = self._hidden((15, 30), (17, 30), approve=1)
        kept = self._hours(hidden)
        messages = set()
        for hours in (0.5, 5, 6, 6.5, 7, 7.5, 8, 8.5, 12):
            with self.subTest(hours=hours):
                args = self._on(first, hours=hours)
                item = self._preview(self.captain, SET_HOURS, args)["items"][0]
                self.assertEqual(
                    (item["hidden_overtime_loss"], item["lowers_overtime"],
                     item["needs_allow_lower_overtime"]),
                    (True, True, False),
                )
                messages.add(self._guard_refuses(
                    self._create, self.captain, SET_HOURS, args).message)
        self.assertEqual(len(messages), 1, messages)
        self.assertEqual(self._hours(hidden), kept)

    def test_hidden_shift_blocks_what_can_split_the_day_again(self):
        first = self._worked((7, 0), (15, 0))
        self._hidden((15, 30), (17, 30))
        self._guard_refuses(self._create, self.captain, DENY, self._on(first))
        for clock in ((14, 0), (15, 0), (15, 10)):
            for action, extra in (
                (CORRECT, {"correction_type": "check_out", "proposed": self._clock(clock)}),
                ("attendance.confirm_checkout", {"check_out": self._clock(clock)}),
            ):
                with self.subTest(action=action, clock=clock):
                    self._guard_refuses(
                        self._create, self.captain, action, self._on(first, **extra)
                    )

    def test_correction_after_a_hidden_shift(self):
        """A time correction also decides the overtime of earlier shifts that day."""
        self._hidden((4, 0), (13, 0))
        later = self._worked((14, 0), (17, 0))
        args = self._on(later, correction_type="check_out", proposed=self._clock((17, 10)))
        item = self._preview(self.captain, CORRECT, args)["items"][0]
        self.assertTrue(item["hidden_overtime_loss"])
        self._guard_refuses(self._create, self.captain, CORRECT, args)

    def test_hidden_shift_that_cannot_lose_overtime(self):
        """No overtime, hours fixed by hand, closed, or earlier in the day: work as usual."""
        first = self._worked((7, 0), (11, 0))
        hidden = self._hidden((11, 30), (13, 0))
        self._write(self.captain, SET_HOURS, self._on(first, hours=3))
        self.assertEqual(self._totals(hidden)["overtime_status"], "none")
        hidden.with_user(self.officer).action_set_recognized_hours(9, "sửa tay")
        self._write(self.captain, SET_HOURS, self._on(first, hours=2))
        self.assertEqual(self._hours(hidden), (8.0, 1.0))
        hidden.with_user(self.officer).action_close_session()
        self._write(self.captain, DENY, self._on(first))
        self.assertEqual(self._hours(hidden), (8.0, 1.0))
        self._write(self.captain, "attendance.undo_deny", self._on(first, hours=4))

    def test_earlier_hidden_shift_does_not_block_the_hours_of_a_later_one(self):
        hidden = self._hidden((4, 0), (13, 0), approve=1)
        later = self._worked((14, 0), (17, 0))
        later.with_user(self.officer).action_captain_overtime(3, "duyệt thử")
        kept = self._hours(hidden)
        self._write(self.captain, CAPTAIN_OT, self._on(
            later, hours=2, allow_lower_overtime=True
        ))
        self._write(self.captain, DENY, self._on(later))
        self.assertEqual(self._hours(hidden), kept)

    def test_deciding_own_overtime_beside_a_hidden_shift(self):
        own = self._pending()
        hidden = self._hidden((19, 0), (20, 0))
        self._write(self.captain, CAPTAIN_OT, self._on(own, hours=3))
        self._write(self.captain, CAPTAIN_OT, self._on(own, hours=0, rejected=True))
        self.assertEqual(self._totals(hidden)["overtime_pending_hours"], 1.0)

    def test_undo_deny_before_a_hidden_shift(self):
        """A denied shift uses no regular hours, so giving some back lowers nothing."""
        first = self._worked((7, 0), (11, 0))
        first.with_user(self.captain).action_deny_session("sai ca")
        self._hidden((11, 30), (16, 30))
        other = self._hidden((17, 0), (21, 30), approve=1)
        self.assertEqual(self._hours(other), (3.0, 1.0))
        self._write(self.captain, "attendance.undo_deny", self._on(first, hours=4))
        self.assertEqual(self._hours(other)[1], 1.0)

    def test_user_who_may_read_the_other_shift_works_as_usual(self):
        first = self._worked((7, 0), (15, 0))
        other = self._hidden((15, 30), (17, 30), approve=1)
        item = self._preview(self.officer, SET_HOURS, self._on(first, hours=7))["items"][0]
        self.assertFalse(item["hidden_overtime_loss"])
        self.assertFalse(item["lowers_overtime"])
        self._write(self.officer, SET_HOURS, self._on(first, hours=7))
        self._write(self.officer, SET_HOURS, self._on(
            first, hours=5, allow_lower_overtime=True
        ))
        self.assertEqual(self._hours(other)[1], 0.0)

    def test_hidden_overtime_that_appears_after_the_card(self):
        self.employee.department_id = self.other_yard
        first = self._worked((7, 0), (15, 0))
        shift_two = self._worked((7, 0), (15, 0), employee=self._second_person())
        single = self._create(
            self.captain, SET_HOURS, self._on(first, hours=6, allow_lower_overtime=True)
        )
        batch = self._create(self.captain, SET_HOURS, {"items": [
            self._on(first, hours=6, allow_lower_overtime=True), self._on(shift_two, hours=7),
        ]})
        hidden = self._worked((15, 30), (17, 30), yard=self.other_yard)
        self.assertEqual(self._totals(hidden)["overtime_pending_hours"], 2.0)
        self._claim(self.captain, single)
        exc = self._guard_refuses(self._execute, self.captain, single)
        self._claim(self.captain, batch)
        results = self._execute(self.captain, batch)["results"]
        self.assertEqual([row["ok"] for row in results], [False, True])
        self.assertEqual(self._totals(hidden)["overtime_pending_hours"], 2.0)
        kept = json.dumps(
            [exc.extra, results, single.error_message, batch.arguments_json], ensure_ascii=False
        )
        for text in ("2 giờ tăng ca", str(hidden.id) + '"', "overtime_seen", "15:30"):
            self.assertNotIn(text, kept)

    # -- moving the start or the end ------------------------------------
    def test_time_corrections(self):
        shift = self._approved()
        cases = {
            "shorter": ((16, 30), 1.5),
            # Longer than standard + cap: taken for a forgotten check-out, hours go to 0.
            "over the cap": ((21, 0), 0.0),
        }
        for name, (clock, left) in cases.items():
            for action, extra in (
                (CORRECT, {"correction_type": "check_out", "proposed": self._clock(clock)}),
                ("attendance.confirm_checkout", {"check_out": self._clock(clock)}),
            ):
                with self.subTest(case=name, action=action):
                    args = self._on(shift, **extra)
                    after = self._preview(self.captain, action, args)["items"][0]["after"]
                    self.assertEqual(after["overtime_approved_hours"], left)
                    self._guard_refuses(self._create, self.captain, action, args)
        self.assertEqual(self._hours(shift), (8.0, 3.5))
        self._write(self.captain, CORRECT, self._on(
            shift, correction_type="check_out", proposed=self._clock((19, 0))
        ))
        self.assertEqual(self._hours(shift), (8.0, 4.0))

    def test_start_moved_to_another_day(self):
        """The hours it leaves free on the old day turn overtime there into regular hours."""
        first, second = self._day_pair()
        proposed = fields.Datetime.to_string(self._utc((23, 0), plus=-1)) + "Z"
        exc = self._guard_refuses(self._create, self.captain, CORRECT, self._on(
            first, correction_type="check_in", proposed=proposed
        ))
        self.assertEqual(exc.extra["items"][0]["other_shifts"][0]["attendance_id"], second.id)

    # -- batches --------------------------------------------------------
    def _second_person(self):
        return self.env["hr.employee"].create({
            "name": "Proposal Employee Two",
            "emp_code": "KV-PROP-002",
            "company_id": self.company.id,
            "department_id": self.yard.id,
            "attendance_manager_id": self.officer.id,
        })

    def test_mixed_batch_is_refused_as_a_whole(self):
        lowered = self._approved()
        safe = self._worked((7, 0), (15, 0), employee=self._second_person())
        items = [self._on(safe, hours=8.5), self._on(lowered, hours=8.5)]
        exc = self._guard_refuses(self._create, self.captain, SET_HOURS, {"items": items})
        self.assertEqual([item["attendance_id"] for item in exc.extra["items"]], [lowered.id])
        self.assertEqual(self._hours(safe), (8.0, 0.0))
        items[1]["allow_lower_overtime"] = True
        self._write_batch(items)
        self.assertEqual(self._hours(safe), (8.0, 0.5))
        self.assertEqual(self._hours(lowered), (8.0, 0.5))

    def _write_batch(self, items):
        proposal = self._create(self.captain, SET_HOURS, {"items": items})
        self._claim(self.captain, proposal)
        return self._execute(self.captain, proposal)

    def test_batch_where_overtime_appeared_after_the_card(self):
        first = self._worked((7, 0), (15, 0))
        second = self._worked((7, 0), (15, 0), employee=self._second_person())
        items = [self._on(first, hours=9), self._on(second, hours=9)]
        proposal = self._create(self.captain, SET_HOURS, {"items": items})
        second.with_user(self.officer).action_set_recognized_hours(11, "sửa tay")
        self._claim(self.captain, proposal)
        results = self._execute(self.captain, proposal)["results"]
        self.assertEqual([row["ok"] for row in results], [True, False])
        self.assertEqual(results[1]["error"], LOWERED)
        self.assertNotIn("error", results[0])
        # The answer was lost: the same key gives it again and writes nothing.
        first.with_user(self.officer).action_set_recognized_hours(8, "sửa tay")
        self.assertEqual(self._execute(self.captain, proposal), {
            "status": "confirmed", "method": "action_set_recognized_hours", "results": results,
        })
        self.assertEqual(self._hours(first), (8.0, 0.0))
        first.with_user(self.officer).action_set_recognized_hours(9, "sửa tay")
        self.assertEqual(self._hours(first), (8.0, 1.0))
        self.assertEqual(self._hours(second), (8.0, 3.0))

    def test_other_failures_in_a_batch_have_a_code(self):
        people = [self._second_person(), self.employee]
        closed, safe = [self._worked((7, 0), (15, 0), employee=person) for person in people]
        moved = self._worked((7, 0), (15, 0), employee=self.env["hr.employee"].create({
            "name": "Proposal Employee Three", "emp_code": "KV-PROP-003",
            "company_id": self.company.id, "department_id": self.other_yard.id,
        }))
        proposal = self._create(self.captain, SET_HOURS, {"items": [
            self._on(shift, hours=7) for shift in (closed, safe, moved)
        ]})
        closed.with_user(self.officer).action_close_session()
        moved._apply_session_vals({"validating_department_manual_id": self.other_yard.id})
        self._claim(self.captain, proposal)
        results = self._execute(self.captain, proposal)["results"]
        self.assertEqual(
            [(row["ok"], row.get("error")) for row in results],
            [(False, "invalid_input"), (True, None), (False, "forbidden")],
        )
        self.assertEqual(self._execute(self.captain, proposal)["results"], results)

    def test_batch_where_nothing_can_be_written(self):
        first = self._worked((7, 0), (15, 0))
        second = self._worked((7, 0), (15, 0), employee=self._second_person())
        proposal = self._create(self.captain, SET_HOURS, {"items": [
            self._on(first, hours=9), self._on(second, hours=9),
        ]})
        for shift in first | second:
            shift.with_user(self.officer).action_set_recognized_hours(11, "sửa tay")
        self._claim(self.captain, proposal)
        exc = self._guard_refuses(self._execute, self.captain, proposal)
        self.assertEqual(len(exc.extra["items"]), 2)
        self.assertEqual(proposal.state, "pending")

    def test_batch_too_large_to_preview(self):
        shift = self._worked((7, 0), (15, 0))
        items = [self._on(shift, hours=8)] * 31
        exc = self._refused(self._preview, self.captain, SET_HOURS, {"items": items}, status=400)
        self.assertEqual((exc.code, exc.extra), ("batch_too_large", {"max_items": 30}))
        items[0] = {**items[0], "allow_lower_overtime": True}
        exc = self._refused(self._create, self.captain, SET_HOURS, {"items": items}, status=400)
        self.assertEqual(exc.code, "batch_too_large")

    def test_large_batch_without_the_flag_is_checked_when_written(self):
        """The live agent may send more than 30 shifts. That keeps working, and stays safe."""
        lowered = self._approved()
        safe = self._worked((7, 0), (15, 0), employee=self._second_person())
        with patch(
            "odoo.addons.hr_attendance_bridge.models.attendance_bridge_overtime"
            ".MAX_REHEARSED_ITEMS", 1,
        ):
            results = self._write_batch(
                [self._on(safe, hours=8.5), self._on(lowered, hours=8.5)]
            )["results"]
        self.assertEqual([row["ok"] for row in results], [True, False])
        self.assertEqual(results[1]["error"], LOWERED)
        self.assertEqual(self._hours(safe), (8.0, 0.5))
        self.assertEqual(self._hours(lowered), (8.0, 3.5))


@tagged("post_install", "-at_install")
class TestOvertimePreview(OvertimeCase):
    def test_preview_equals_the_write(self):
        checkout = {"check_out": self._clock((17, 0))}
        cases = [
            (self.captain, SET_HOURS, {"hours": 12}),
            (self.captain, SET_HOURS, {"hours": 9}),
            (self.captain, SET_HOURS, {"hours": 5}),
            (self.captain, CAPTAIN_OT, {"hours": 1}),
            (self.captain, CAPTAIN_OT, {"hours": 0, "rejected": True}),
            (self.captain, DENY, {}),
            (self.captain, "attendance.confirm_checkout", checkout),
            (self.captain, CORRECT, {"correction_type": "check_in", "proposed": self._clock((8, 0))}),
            (self.officer, "attendance.restore", {"hours": 6}),
        ]
        for number, (user, action, extra) in enumerate(cases):
            with self.subTest(action=action, extra=extra):
                employee = self.env["hr.employee"].create({
                    "name": f"Preview Employee {number}",
                    "emp_code": f"KV-PREV-{number:03}",
                    "company_id": self.company.id,
                    "department_id": self.yard.id,
                    "attendance_manager_id": self.officer.id,
                })
                shift = self._approved(employee=employee)
                before = self._totals(shift)
                args = self._on(shift, **extra)
                item = self._preview(user, action, args)["items"][0]
                self.assertTrue(item["ok"], item["message"])
                self.assertEqual(item["before"], before)
                self.assertEqual(self._totals(shift), before)
                self._write(user, action, {**args, "allow_lower_overtime": True})
                self.assertEqual(item["after"], self._totals(shift))

    def test_answer_shape_and_refused_targets(self):
        shift = self._approved()
        result = self._preview(self.captain, SET_HOURS, self._on(shift, hours=8.5))
        self.assertEqual(
            {key: result[key] for key in result if key != "items"},
            {"action_type": SET_HOURS, "lowers_overtime": True, "needs_allow_lower_overtime": True},
        )
        item = result["items"][0]
        self.assertEqual(set(item), {
            "ok", "error", "message", "attendance_id", "name", "emp_code", "work_date", "shift",
            "before", "after", "other_shifts", "hidden_overtime_loss", "lowers_overtime",
            "needs_allow_lower_overtime",
        })
        self.assertEqual(item["work_date"], fields.Date.to_string(self.day))
        self._refused(
            self._preview, self.other_captain, SET_HOURS, self._on(shift, hours=8.5)
        )
        exc = self._refused(self._preview, self.captain, "kpi.lock", {}, status=400)
        self.assertEqual(exc.code, "preview_unsupported")

    def test_write_that_would_fail(self):
        denied = self._worked((7, 0), (15, 0))
        denied.with_user(self.captain).action_deny_session("sai ca")
        item = self._preview(
            self.captain, "attendance.undo_deny", self._on(denied, hours=12)
        )["items"][0]
        self.assertEqual((item["ok"], item["error"], item["after"]), (False, "invalid_input", None))
        self.assertTrue(item["message"])

    # -- nothing stays, nothing leaves ----------------------------------
    def _database(self):
        """Row count and content of every table."""
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("""
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE c.relkind = 'r' AND n.nspname = 'public' ORDER BY 1
        """)
        found = {}
        for (table,) in cr.fetchall():
            cr.execute(
                f'SELECT count(*), sum(hashtextextended(t::text, 0)) FROM "{table}" t'  # noqa: S608
            )
            found[table] = cr.fetchone()
        return found

    def _all_actions(self, shift):
        return [
            (self.captain, SET_HOURS, self._on(shift, hours=8.5)),
            (self.captain, CAPTAIN_OT, self._on(shift, hours=1)),
            (self.captain, DENY, self._on(shift)),
            (self.captain, "attendance.confirm_checkout", self._on(
                shift, check_out=self._clock((17, 0)))),
            (self.captain, CORRECT, self._on(
                shift, correction_type="check_in", proposed=self._clock((8, 0)))),
            (self.officer, "attendance.restore", self._on(shift, hours=6)),
        ]

    def test_preview_saves_and_sends_nothing(self):
        shift = self._approved()
        self._worked((19, 0), (20, 0))
        self.env.cr.flush()  # runs what creating the shifts queued
        before = self._database()
        self.assertGreater(len(before), 200)
        cr = self.env.cr
        queues = [cr.precommit, cr.postcommit, cr.prerollback, cr.postrollback]
        queued = [(len(queue._funcs), dict(queue.data)) for queue in queues]
        invalidated = set(self.env.registry.cache_invalidated)

        def outside(*_args, **_kwargs):
            raise AssertionError("the preview opened a connection")

        # TransactionCase already turns a commit or a rollback of the cursor into a failure.
        with patch.object(socket.socket, "connect", outside), patch.object(
            type(self.env["mail.mail"]), "create", outside
        ), patch.object(type(self.env["bus.bus"]), "_sendone", outside):
            for user, action, args in self._all_actions(shift):
                with self.subTest(action=action):
                    item = self._preview(user, action, args)["items"][0]
                    self.assertTrue(item["ok"], item["message"])
                    self.assertNotEqual(item["before"], item["after"])
                    self.assertEqual(
                        [(len(queue._funcs), dict(queue.data)) for queue in queues], queued
                    )
        after = self._database()
        self.assertEqual(
            {table for table in before if before[table] != after[table]}, set()
        )
        self.assertEqual(set(self.env.registry.cache_invalidated), invalidated)

    def test_the_check_above_sees_a_real_write(self):
        shift = self._approved()
        before = self._database()
        shift.with_user(self.captain).action_set_recognized_hours(8.5, "sửa tay")
        after = self._database()
        changed = {table for table in before if before[table] != after[table]}
        self.assertLessEqual({"hr_attendance", "hr_attendance_hour_decision"}, changed)

    def test_callbacks_queued_by_the_write_are_dropped(self):
        shift = self._approved()
        cr = self.env.cr
        cr.flush()
        names = ("postcommit", "prerollback", "postrollback")
        ran = []
        for name in names:
            queue = getattr(cr, name)
            self.addCleanup(queue.clear)
            queue.clear()
            queue.data.update({
                "test.ordered": OrderedSet(["old"]), "test.nested": {"list": ["old"]},
            })
            queue.add(partial(ran.append, f"{name} kept"))
        bridge = type(self.env["hr.attendance.bridge"])
        original = bridge._apply_stored_write

        def noisy(this, *args, **kwargs):
            for name in names:
                queue = getattr(this.env.cr, name)
                queue.add(partial(ran.append, f"{name} dropped"))
                queue.data.setdefault("test.ordered", OrderedSet()).add("new")
                queue.data.setdefault("test.nested", {"list": []})["list"].append("new")
                queue.data["test.new"] = 1
            this.env.cr.precommit.add(partial(ran.append, "precommit"))
            return original(this, *args, **kwargs)

        with patch.object(bridge, "_apply_stored_write", noisy):
            self._preview(self.captain, SET_HOURS, self._on(shift, hours=8.5))
        ran.clear()  # the write's own flush runs precommit callbacks inside the savepoint
        cr.precommit.run()
        for name in names:
            queue = getattr(cr, name)
            self.assertEqual(set(queue.data), {"test.ordered", "test.nested"}, name)
            self.assertEqual(list(queue.data["test.ordered"]), ["old"], name)
            self.assertEqual(queue.data["test.nested"], {"list": ["old"]}, name)
            queue.run()
        self.assertEqual(ran, [f"{name} kept" for name in names])

    def test_no_stale_values_after_a_preview(self):
        shift = self._approved()
        names = [
            "session_state", "overtime_state", "recognized_regular_hours", "worked_hours",
            "payroll_regular_hours", "payroll_overtime_hours", "effective_check_in", "check_out",
            "can_undo_deny", "captain_approved_hours",
        ]
        sheet = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain).create({
            "department_id": self.yard.id, "date_from": self.day, "date_to": self.day,
        })

        def seen():
            payload = sheet._prepare_timesheet()
            rows = [
                (row["code"], row["regular"], row["overtime"])
                for value in payload.values() if isinstance(value, list)
                for row in value if isinstance(row, dict) and row.get("code")
            ]
            mine = shift.with_user(self.captain)
            return [mine[name] for name in names], shift.overtime_case_ids.state, rows

        before = seen()
        self.assertIn((self.employee.emp_code, 8.0, 3.5), before[2])
        for user, action, args in self._all_actions(shift):
            with self.subTest(action=action):
                self._preview(user, action, args)
                # No invalidation here: the rest of the request reads the same cache.
                self.assertEqual(seen(), before)

    def test_large_batch(self):
        """The largest batch. The log shows how long it takes; the agent waits 5 seconds."""
        employees = self.env["hr.employee"].create([{
            "name": f"Batch Employee {number}",
            "emp_code": f"KV-BATCH-{number:03}",
            "company_id": self.company.id,
            "department_id": self.yard.id,
        } for number in range(30)])
        items = [
            self._on(self._worked((7, 0), (18, 30), employee=employee), hours=12)
            for employee in employees
        ]
        self.env.invalidate_all()
        started = clock_time.monotonic()
        result = self._preview(self.captain, SET_HOURS, {"items": items})
        seconds = clock_time.monotonic() - started
        _logger.info("preview of %s shifts: %.2f s", len(items), seconds)
        self.assertEqual(len(result["items"]), 30)
        self.assertTrue(all(item["ok"] for item in result["items"]))
        self.assertEqual(
            [item["emp_code"] for item in result["items"]], employees.mapped("emp_code")
        )


@tagged("post_install", "-at_install")
class TestOvertimeLocks(TransactionCase):
    """Two real connections: the bot on one, a captain saving in Odoo on the other."""

    def setUp(self):
        super().setUp()
        connection = db_connect(self.env.cr.dbname)
        self.bot_cr, self.captain_cr = connection.cursor(), connection.cursor()
        self.addCleanup(self.captain_cr.close)
        self.addCleanup(self.bot_cr.close)
        self.officer = self.env.ref("base.user_admin")
        self.assertTrue(self.officer.has_group("hr_attendance.group_hr_attendance_officer"))
        self.day = self.env["hr.attendance"]._local_day(fields.Datetime.now()) - timedelta(days=2)
        env = api.Environment(self.bot_cr, SUPERUSER_ID, {})
        self.employee_id = env["hr.employee"].create({
            "name": "Lock Employee", "emp_code": "KV-LOCK-001",
        }).id
        self.bot_cr.commit()
        self.addCleanup(self._delete_committed)

    def _delete_committed(self):
        for cr in (self.captain_cr, self.bot_cr):
            cr.rollback()
        env = api.Environment(self.bot_cr, SUPERUSER_ID, {})
        env.transaction.reset()
        shifts = env["hr.attendance"].search([("employee_id", "=", self.employee_id)])
        env["hr.attendance.bridge.proposal"].search(
            [("attendance_id", "in", shifts.ids)]
        ).unlink()
        shifts.unlink()
        env["hr.employee"].browse(self.employee_id).unlink()
        self.bot_cr.commit()

    def _utc(self, clock):
        local = PORTAL_TZ.localize(datetime.combine(self.day, time(*clock)))
        return local.astimezone(pytz.UTC).replace(tzinfo=None)

    def _worked(self, cr, start, end):
        env = api.Environment(cr, SUPERUSER_ID, {})
        shift = env["hr.attendance"].create(
            {"employee_id": self.employee_id, "check_in": self._utc(start)}
        )
        shift.with_context(attendance_original_punch=True).write({"check_out": self._utc(end)})
        env.flush_all()
        return shift.id

    def _args(self, shift_id, hours):
        return {
            "emp_code": "KV-LOCK-001", "attendance_id": shift_id, "hours": hours,
            "date": fields.Date.to_string(self.day), "reason": "lý do thử",
        }

    def _bridge(self):
        env = api.Environment(self.bot_cr, self.officer.id, {})
        return env["hr.attendance.bridge"]

    def _proposal(self, shift_id, hours):
        """A claimed proposal, ready to be confirmed."""
        bridge = self._bridge()
        created = bridge.create_proposal({
            "action_type": SET_HOURS, "summary": "Đề xuất thử",
            "arguments": self._args(shift_id, hours),
        })
        bridge.claim_proposal(created["id"], {"idempotency_key": "lock"})
        self.bot_cr.commit()
        return created["id"]

    def _confirm(self, proposal_id):
        """Confirm the way the web server does, with Odoo's own retry."""
        tries = []

        def attempt():
            tries.append(1)
            try:
                return self._bridge().execute_proposal(proposal_id, {"idempotency_key": "lock"})
            except BridgeHttpError as exc:  # the controller turns it into an answer
                return {"status": exc.code}

        return retrying(attempt, env=self._bridge().env)["status"], len(tries)

    def _totals(self, shift_id):
        self.captain_cr.rollback()
        env = api.Environment(self.captain_cr, SUPERUSER_ID, {})
        env.transaction.reset()
        return env["hr.attendance.bridge"]._hour_totals(env["hr.attendance"].browse(shift_id))

    def _overtime(self, shift_id):
        totals = self._totals(shift_id)
        return totals["overtime_pending_hours"] + totals["overtime_approved_hours"]

    def _is_locked(self, cr, shift_id):
        try:
            with cr.savepoint(flush=False):
                cr.execute(
                    "SELECT id FROM hr_attendance WHERE id = %s FOR UPDATE NOWAIT",
                    (shift_id,), log_exceptions=False,
                )
        except psycopg2.errors.LockNotAvailable:
            return True
        return False

    def test_locks_are_gone_when_the_preview_answers(self):
        shift_id = self._worked(self.bot_cr, (7, 0), (15, 0))
        self.bot_cr.commit()
        bridge = self._bridge()
        locked_during = []
        original = type(bridge)._apply_stored_write

        def watched(this, *args, **kwargs):
            result = original(this, *args, **kwargs)
            this.env.flush_all()
            locked_during.append(self._is_locked(self.captain_cr, shift_id))
            return result

        with patch.object(type(bridge), "_apply_stored_write", watched):
            item = bridge.preview_proposal(
                {"action_type": SET_HOURS, "arguments": self._args(shift_id, 9)}
            )["items"][0]
        self.assertTrue(item["ok"], item["message"])
        self.assertEqual(locked_during, [True], "the check must be able to see a lock")
        # The transaction of the preview is still open here.
        self.assertFalse(self._is_locked(self.captain_cr, shift_id))

    @mute_logger("odoo.sql_db")
    def test_captain_saving_the_same_day_never_deadlocks(self):
        # The later shift has the lower id: the bot used to lock it first, while a
        # captain saving the morning shift locks that one first and this one second.
        evening_id = self._worked(self.bot_cr, (15, 30), (17, 30))
        morning_id = self._worked(self.bot_cr, (7, 0), (15, 0))
        self.assertLess(evening_id, morning_id)
        self.bot_cr.commit()
        proposal_id = self._proposal(morning_id, 9)
        Attendance = type(self.env["hr.attendance"])
        original = Attendance._classify_days
        holds_morning, failed = threading.Event(), []

        def paused(this, *args, **kwargs):
            if this.env.cr is self.captain_cr and not holds_morning.is_set():
                this.env.flush_all()
                holds_morning.set()
                # Past PostgreSQL's deadlock check of the bot, so a deadlock would
                # hit the captain.
                clock_time.sleep(1.5)
            return original(this, *args, **kwargs)

        env = api.Environment(self.captain_cr, self.officer.id, {})

        def save():
            try:
                env["hr.attendance"].browse(morning_id).action_set_recognized_hours(6, "sửa tay")
                self.captain_cr.commit()
            except Exception as exc:  # noqa: BLE001
                failed.append(repr(exc))
                self.captain_cr.rollback()

        with patch.object(Attendance, "_classify_days", paused):
            captain = threading.Thread(target=save)
            captain.start()
            self.assertTrue(holds_morning.wait(30))
            status, tries = self._confirm(proposal_id)
            captain.join(30)
        self.assertEqual(failed, [], "the captain's save must not be the one that fails")
        self.assertEqual(status, "confirmed")
        self.assertGreater(tries, 1)
        totals = self._totals(morning_id)
        self.assertEqual((totals["regular_hours"], totals["overtime_approved_hours"]), (8.0, 1.0))

    def _race(self, proposal_id, save):
        """The captain has saved but not committed when the bot confirms."""
        save()
        commit = threading.Timer(0.7, self.captain_cr.commit)
        commit.start()
        status, tries = self._confirm(proposal_id)
        commit.join(30)
        return status, tries

    @mute_logger("odoo.sql_db")
    def test_overtime_saved_at_the_same_moment_is_seen(self):
        shift_id = self._worked(self.bot_cr, (7, 0), (15, 0))
        self.bot_cr.commit()
        proposal_id = self._proposal(shift_id, 9)
        captain_env = api.Environment(self.captain_cr, self.officer.id, {})

        def save():
            captain_env["hr.attendance"].browse(shift_id).action_set_recognized_hours(
                11.5, "sửa tay"
            )
            captain_env.flush_all()

        self.assertEqual(self._race(proposal_id, save)[0], LOWERED)
        self.assertEqual(self._overtime(shift_id), 3.5)

    @mute_logger("odoo.sql_db")
    def test_earlier_shift_created_at_the_same_moment(self):
        """It takes part of the standard day, so the target gets overtime the bot must see."""
        shift_id = self._worked(self.bot_cr, (7, 0), (15, 0))
        self.bot_cr.commit()
        proposal_id = self._proposal(shift_id, 9)
        status, _tries = self._race(
            proposal_id, lambda: self._worked(self.captain_cr, (4, 0), (6, 30))
        )
        self.assertEqual(status, LOWERED)
        self.assertEqual(self._overtime(shift_id), 2.5)

    @mute_logger("odoo.sql_db")
    def test_captain_deciding_overtime_never_deadlocks(self):
        """An overtime decision writes the case first and the shift after it."""
        shift_id = self._worked(self.bot_cr, (7, 0), (18, 30))
        self.bot_cr.commit()
        proposal_id = self._proposal(shift_id, 12)
        env = api.Environment(self.captain_cr, self.officer.id, {})
        Attendance = type(self.env["hr.attendance"])
        original = Attendance._apply_session_vals
        holds_case, failed = threading.Event(), []

        def paused(this, vals):
            if this.env.cr is self.captain_cr and not holds_case.is_set():
                this.env["hr.attendance.overtime.case"].flush_model()
                holds_case.set()
                clock_time.sleep(1.5)
            return original(this, vals)

        def save():
            try:
                env["hr.attendance"].browse(shift_id).action_captain_overtime(2, "duyệt tay")
                self.captain_cr.commit()
            except Exception as exc:  # noqa: BLE001
                failed.append(repr(exc))
                self.captain_cr.rollback()

        with patch.object(Attendance, "_apply_session_vals", paused):
            captain = threading.Thread(target=save)
            captain.start()
            self.assertTrue(holds_case.wait(30))
            status, tries = self._confirm(proposal_id)
            captain.join(30)
        self.assertEqual(failed, [], "the captain's save must not be the one that fails")
        self.assertEqual(status, "confirmed")
        self.assertGreater(tries, 1)
        self.assertEqual(self._overtime(shift_id), 4.0)

    @mute_logger("odoo.sql_db")
    def test_later_shift_created_at_the_same_moment(self):
        """The bot cannot see it yet, and does not take its overtime either."""
        shift_id = self._worked(self.bot_cr, (7, 0), (15, 0))
        self.bot_cr.commit()
        proposal_id = self._proposal(shift_id, 6)
        created = []
        status, tries = self._race(
            proposal_id,
            lambda: created.append(self._worked(self.captain_cr, (15, 30), (17, 30))),
        )
        self.assertEqual((status, tries), ("confirmed", 1))
        self.assertEqual(self._overtime(created[0]), 2.0)
        # From now on the bot sees it.
        self.bot_cr.rollback()
        item = self._bridge().preview_proposal(
            {"action_type": SET_HOURS, "arguments": self._args(shift_id, 5)}
        )["items"][0]
        self.assertTrue(item["needs_allow_lower_overtime"], item)


@tagged("post_install", "-at_install")
class TestOvertimeHttp(OvertimeCase, HttpCase):
    def _post(self, body, route="/attendance/proposals"):
        token = sign({
            "sub": "test-http", "aud": "odoo-agent", "odoo_uid": self.captain.id,
            "exp": int(clock_time.time()) + 60,
        })
        with patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": SECRET}):
            response = self.url_open(route, data=json.dumps(body), headers={
                "Authorization": f"Bearer {token}", "Content-Type": "application/json",
            })
        return response.status_code, response.json()

    def test_preview_and_refusal(self):
        shift = self._approved()
        body = {"action_type": SET_HOURS, "arguments": self._on(shift, hours=8.5)}
        status, answer = self._post(body, "/attendance/proposals/preview")
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["items"][0]["after"]["overtime_approved_hours"], 0.5)
        status, answer = self._post({**body, "summary": "Đề xuất thử"})
        self.assertEqual((status, answer["error"]), (400, LOWERED))
        self.assertEqual(answer["items"][0]["attendance_id"], shift.id)
        self.assertEqual(self._hours(shift), (8.0, 3.5))
