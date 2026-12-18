# -*- coding: utf-8 -*-

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytz
import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
MODEL_PATH = "odoo.addons.hr_attendance_chatbot.models.attendance_chatbot"


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _litellm_reply(message):
    return _FakeResponse({"choices": [{"message": message}]})


@tagged("post_install", "-at_install")
class TestAttendanceChatbot(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.company.attendance_captain_edit_days = 3
        cls.location_a = cls.env["hr.attendance.location"].create({
            "name": "Chatbot Lot A",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.location_b = cls.env["hr.attendance.location"].create({
            "name": "Chatbot Lot B",
            "latitude": 10.83,
            "longitude": 106.64,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.department_a = cls.env["hr.department"].create({
            "name": "Chatbot Site A",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location_a.id,
        })
        cls.department_b = cls.env["hr.department"].create({
            "name": "Chatbot Site B",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location_b.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Chatbot Employee",
            "emp_code": "KV-CHAT-001",
            "pin": "1357",
            "attendance_portal_enabled": True,
            "company_id": cls.company.id,
            "department_id": cls.department_a.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="chatbot_captain_a",
            password="chatbot-pass",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.tz = "Asia/Ho_Chi_Minh"
        cls.captain.hr_authorized_department_ids = cls.department_a
        cls.captain_b = new_test_user(
            cls.env,
            login="chatbot_captain_b",
            password="chatbot-pass",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain_b.tz = "Asia/Ho_Chi_Minh"
        cls.captain_b.hr_authorized_department_ids = cls.department_b
        cls.officer = new_test_user(
            cls.env,
            login="chatbot_officer",
            password="chatbot-pass",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.officer.tz = "Asia/Ho_Chi_Minh"
        cls.employee.attendance_manager_id = cls.officer
        cls.internal = new_test_user(
            cls.env,
            login="chatbot_internal",
            password="chatbot-pass",
            groups="base.group_user",
        )

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("hr_attendance_chatbot.litellm_base_url", "http://litellm.test")
        icp.set_param("hr_attendance_chatbot.litellm_model", "test-model")
        icp.set_param("hr_attendance_chatbot.litellm_api_key", "test-key")
        icp.set_param("hr_attendance_chatbot.retention_days", "90")

    # -- helpers ---------------------------------------------------------
    def _chatbot(self, user=None):
        model = self.env["hr.attendance.chatbot"]
        return model.with_user(user) if user else model

    def _ict(self, days_ago, hour, minute=0, days_from_now=None):
        if days_from_now is not None:
            base = datetime.now(PORTAL_TZ).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            ) + timedelta(days=days_from_now)
        else:
            base = datetime.now(PORTAL_TZ).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            ) - timedelta(days=days_ago)
        return base.astimezone(pytz.UTC).replace(tzinfo=None)

    def _shift(self, days_ago, hours, employee=None, in_department=None, day_shift=True):
        start_local_hour = 8 if day_shift else 14
        start = self._ict(days_ago, start_local_hour)
        end = start + timedelta(hours=hours)
        values = {
            "employee_id": (employee or self.employee).id,
            "check_in": start,
            "check_out": end,
        }
        if in_department:
            values["in_department_id"] = in_department.id
            values["out_department_id"] = in_department.id
            values["in_location_id"] = in_department.attendance_location_id.id
            values["out_location_id"] = in_department.attendance_location_id.id
        return self.env["hr.attendance"].create(values)

    def _make_proposal(self, attendance, method="action_set_recognized_hours",
                       arguments=None, user=None):
        user = user or self.captain
        return self.env["hr.attendance.chat.proposal"].sudo().create({
            "user_id": user.id,
            "attendance_id": attendance.id,
            "method": method,
            "argument_json": json.dumps(arguments or {}),
            "reason": "test reason",
            "summary_vi": "test summary",
            "expires_at": fields.Datetime.now() + timedelta(minutes=30),
        })

    # -- eligibility / configuration ------------------------------------
    def test_session_status_and_configuration(self):
        self.assertTrue(self._chatbot(self.captain).session_status()["enabled"])
        self.assertTrue(self._chatbot(self.officer).session_status()["enabled"])
        internal_status = self._chatbot(self.internal).session_status()
        self.assertFalse(internal_status["eligible"])
        self.assertFalse(internal_status["enabled"])
        self.assertIn("đội trưởng", internal_status["offline_reason"])

        self.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.litellm_model", ""
        )
        captain_status = self._chatbot(self.captain).session_status()
        self.assertTrue(captain_status["eligible"])
        self.assertFalse(captain_status["enabled"])
        self.assertIn("chưa được cấu hình", captain_status["offline_reason"])

    def test_internal_user_cannot_use_chat(self):
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).chat_history()
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).chat_send("hello")

    # -- search / detail ------------------------------------------------
    def test_search_attendances_scopes_and_local_day(self):
        shift = self._shift(1, 8)
        result = self._chatbot(self.officer)._run_tool("search_attendances", {
            "employee_query": "KV-CHAT-001",
        })
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["attendances"][0]["attendance_id"], shift.id)
        self.assertEqual(result["attendances"][0]["emp_code"], "KV-CHAT-001")

        local_day = fields.Date.to_string(
            self._chatbot(self.officer)._attendance_work_date(shift)
        )
        result = self._chatbot(self.officer)._run_tool("search_attendances", {
            "work_date": local_day,
        })
        self.assertIn(shift.id, [row["attendance_id"] for row in result["attendances"]])

        result = self._chatbot(self.officer)._run_tool("search_attendances", {
            "work_date": "2020-01-01",
        })
        self.assertEqual(result["count"], 0)

    def test_review_queue_excludes_closed_and_foreign_lot(self):
        pending = self._shift(1, 4)
        pending._apply_session_vals({
            "session_state": "pending_review",
            "exception_code": "missing_checkout",
        })
        closed = self._shift(2, 4)
        closed._apply_session_vals({
            "session_state": "pending_review",
            "exception_code": "missing_checkout",
        })
        closed.with_user(self.officer).action_close_session()

        officer_result = self._chatbot(self.officer)._run_tool(
            "search_attendances", {"review_queue": True}
        )
        officer_ids = [row["attendance_id"] for row in officer_result["attendances"]]
        self.assertIn(pending.id, officer_ids)
        self.assertNotIn(closed.id, officer_ids)

        foreign_result = self._chatbot(self.captain_b)._run_tool(
            "search_attendances", {"review_queue": True}
        )
        foreign_ids = [row["attendance_id"] for row in foreign_result["attendances"]]
        self.assertNotIn(pending.id, foreign_ids)

    def test_detail_tool_errors_are_returned_not_raised(self):
        result = self._chatbot(self.captain)._run_tool(
            "get_attendance_detail", {"attendance_id": "bad"}
        )
        self.assertIn("error", result)
        result = self._chatbot(self.captain)._run_tool(
            "get_attendance_detail", {"attendance_id": 999999999}
        )
        self.assertIn("error", result)
        result = self._chatbot(self.captain)._run_tool(
            "get_attendance_detail", {"attendance_id": None}
        )
        self.assertIn("error", result)

    def test_detail_tool_reports_can_decide_and_blocked_reason(self):
        recent = self._shift(1, 8)
        old = self._shift(10, 8)
        detail = self._chatbot(self.captain)._run_tool(
            "get_attendance_detail", {"attendance_id": recent.id}
        )["attendance"]
        self.assertTrue(detail["can_decide_session"])
        self.assertFalse(detail["write_blocked"])
        old_detail = self._chatbot(self.captain)._run_tool(
            "get_attendance_detail", {"attendance_id": old.id}
        )["attendance"]
        self.assertFalse(old_detail["can_decide_session"])
        self.assertTrue(old_detail["write_blocked"])

    def test_search_serializes_visible_shift_with_foreign_location(self):
        foreign = self._shift(1, 8, in_department=self.department_b)
        result = self._chatbot(self.captain)._run_tool("search_attendances", {
            "employee_query": "KV-CHAT-001",
        })
        rows = {row["attendance_id"]: row for row in result["attendances"]}
        self.assertIn(foreign.id, rows)
        self.assertEqual(rows[foreign.id]["workplace"], "")
        self.assertFalse(rows[foreign.id]["can_decide_session"])

    def test_malformed_tool_arguments_return_error(self):
        chatbot = self._chatbot(self.captain)
        cases = [
            ("search_attendances", {"work_date": "not-a-date"}),
            ("search_attendances", {"limit": "abc"}),
            ("search_attendances", {"limit": True}),
            ("search_attendances", {"employee_query": 123}),
            ("search_attendances", {"review_queue": "maybe"}),
            ("get_attendance_detail", {"attendance_id": "abc"}),
            ("propose_set_recognized_hours", {"attendance_id": 1, "hours": "abc", "reason": "x"}),
            ("propose_captain_overtime", {"attendance_id": 1, "hours": 1, "reason": "x",
                                          "rejected": "maybe"}),
            ("unknown_tool", {}),
        ]
        for name, arguments in cases:
            with self.subTest(name=name, arguments=arguments):
                result = chatbot._run_tool(name, arguments)
                self.assertIsInstance(result, dict)
                self.assertIn("error", result)
        result = chatbot._run_tool("search_attendances", {"unknown_extra": 1})
        self.assertIn("attendances", result)

    # -- reduce regular --------------------------------------------------
    def test_reduce_preview_allows_more_than_elapsed_and_splits_overtime(self):
        shift = self._shift(1, 8)
        chatbot = self._chatbot(self.captain)
        result = chatbot._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 10,
            "reason": "Làm thêm ngoài ca",
        })
        self.assertTrue(result["awaiting_user_confirm"], result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(result["proposal_id"])
        self.assertEqual(proposal.get_arguments()["hours"], 10.0)
        self.assertIn("tăng ca", proposal.summary_vi)

        chatbot.confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "confirmed")
        self.assertAlmostEqual(shift.recognized_regular_hours, 8.0, places=4)
        self.assertAlmostEqual(shift.payroll_regular_hours, 8.0, places=4)
        self.assertAlmostEqual(shift.payroll_overtime_hours, 2.0, places=4)
        self.assertEqual(shift.overtime_state, "captain_reviewed")

    def test_reduce_rounds_hours_like_portal(self):
        shift = self._shift(1, 8)
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 7.2,
            "reason": "Về sớm",
        })
        self.assertTrue(result["awaiting_user_confirm"], result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(result["proposal_id"])
        self.assertEqual(proposal.get_arguments()["hours"], 7.0)

    def test_legacy_tool_name_and_proposal_method_aliases(self):
        shift = self._shift(1, 8)
        chatbot = self._chatbot(self.captain)
        tool_names = {
            tool["function"]["name"] for tool in chatbot._tool_definitions()
        }
        self.assertIn("propose_set_recognized_hours", tool_names)
        self.assertNotIn("propose_reduce_regular", tool_names)

        result = chatbot._run_tool("propose_reduce_regular", {
            "attendance_id": shift.id,
            "hours": 6,
            "reason": "Legacy tool alias",
        })
        self.assertTrue(result.get("awaiting_user_confirm"), result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(
            result["proposal_id"]
        )
        self.assertEqual(proposal.method, "action_set_recognized_hours")
        chatbot.confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "confirmed")
        self.assertAlmostEqual(shift.payroll_regular_hours, 6.0, places=4)

        legacy_shift = self._shift(2, 8)
        legacy_proposal = self._make_proposal(
            legacy_shift,
            method="action_reduce_regular",
            arguments={"hours": 7, "reason": "Legacy stored proposal"},
        )
        chatbot.confirm_proposal(legacy_proposal.id)
        self.assertEqual(legacy_proposal.state, "confirmed")
        self.assertAlmostEqual(legacy_shift.payroll_regular_hours, 7.0, places=4)

    def test_reduce_missing_checkout_auto_closes(self):
        start = fields.Datetime.now() - timedelta(hours=3)
        shift = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
        })
        self.assertFalse(shift.check_out)
        chatbot = self._chatbot(self.captain)
        result = chatbot._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 2,
            "reason": "Quên chấm ra",
        })
        self.assertTrue(result["awaiting_user_confirm"], result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(result["proposal_id"])
        self.assertIn("Tự động chốt giờ ra", proposal.summary_vi)
        chatbot.confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "confirmed")
        self.assertTrue(shift.check_out or shift.effective_check_out)
        self.assertAlmostEqual(shift.payroll_regular_hours, 2.0, places=4)

        zero = chatbot._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 0,
            "reason": "test",
        })
        # The shift now has a check-out; zero hours is a valid explicit total.
        self.assertTrue(zero.get("awaiting_user_confirm", False), zero)

    def test_reduce_missing_checkout_rejects_zero(self):
        start = fields.Datetime.now() - timedelta(hours=3)
        shift = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
        })
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 0,
            "reason": "Quên chấm ra",
        })
        self.assertIn("error", result)

    def test_captain_window_and_foreign_lot_block_proposal(self):
        old = self._shift(10, 8)
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": old.id,
            "hours": 6,
            "reason": "Cũ",
        })
        self.assertIn("error", result)
        self.assertIn("Captains can only change shifts", result["error"])

        foreign = self._shift(1, 8, in_department=self.department_b)
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": foreign.id,
            "hours": 6,
            "reason": "Bãi khác",
        })
        self.assertIn("error", result)
        # Officer can still propose on the same shift.
        result = self._chatbot(self.officer)._run_tool("propose_set_recognized_hours", {
            "attendance_id": foreign.id,
            "hours": 6,
            "reason": "HR điều chỉnh",
        })
        self.assertTrue(result.get("awaiting_user_confirm"), result)

    def test_closed_session_and_closed_overtime_case_block_reduce(self):
        closed = self._shift(1, 8)
        closed.with_user(self.officer).action_close_session()
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": closed.id,
            "hours": 7,
            "reason": "test",
        })
        self.assertIn("error", result)

        shift = self._shift(2, 10)
        case = shift.overtime_case_ids[:1]
        self.assertTrue(case)
        case.sudo().write({"state": "closed"})
        result = self._chatbot(self.captain)._run_tool("propose_set_recognized_hours", {
            "attendance_id": shift.id,
            "hours": 7,
            "reason": "test",
        })
        self.assertIn("error", result)

    # -- captain overtime ------------------------------------------------
    def test_captain_overtime_approval_and_cap(self):
        shift = self._shift(1, 10)
        self.assertEqual(shift.overtime_state, "pending_captain")
        chatbot = self._chatbot(self.captain)

        over_cap = chatbot._run_tool("propose_captain_overtime", {
            "attendance_id": shift.id,
            "hours": 5,
            "reason": "Vượt hạn mức",
            "rejected": False,
        })
        self.assertIn("error", over_cap)

        result = chatbot._run_tool("propose_captain_overtime", {
            "attendance_id": shift.id,
            "hours": 2,
            "reason": "Làm thêm",
            "rejected": "false",
        })
        self.assertTrue(result.get("awaiting_user_confirm"), result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(result["proposal_id"])
        self.assertFalse(proposal.get_arguments()["rejected"])
        chatbot.confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "confirmed")
        case = shift.overtime_case_ids[:1]
        self.assertEqual(case.state, "captain_reviewed")
        self.assertAlmostEqual(shift.payroll_overtime_hours, 2.0, places=4)
        self.assertEqual(shift.overtime_state, "captain_reviewed")

    def test_captain_overtime_reject(self):
        shift = self._shift(2, 10)
        chatbot = self._chatbot(self.captain)
        result = chatbot._run_tool("propose_captain_overtime", {
            "attendance_id": shift.id,
            "hours": 2,
            "reason": "Không được duyệt",
            "rejected": True,
        })
        self.assertTrue(result.get("awaiting_user_confirm"), result)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(result["proposal_id"])
        self.assertEqual(proposal.get_arguments()["hours"], 0.0)
        self.assertTrue(proposal.get_arguments()["rejected"])
        chatbot.confirm_proposal(proposal.id)
        case = shift.overtime_case_ids[:1]
        # action_record_captain records a rejection as captain_reviewed with 0 hours.
        self.assertEqual(case.state, "captain_reviewed")
        self.assertAlmostEqual(case.captain_hours, 0.0, places=4)
        self.assertAlmostEqual(shift.payroll_overtime_hours, 0.0, places=4)

    def test_captain_overtime_without_case_returns_error(self):
        shift = self._shift(1, 8)
        old_shift = shift
        # create a second short shift on another day with no overtime case
        short = self._shift(2, 4)
        self.assertFalse(short.overtime_case_ids)
        result = self._chatbot(self.captain)._run_tool("propose_captain_overtime", {
            "attendance_id": short.id,
            "hours": 1,
            "reason": "test",
            "rejected": False,
        })
        self.assertIn("error", result)
        self.assertTrue(old_shift.exists())

    # -- proposal security / lifecycle ----------------------------------
    def test_acl_prevents_client_tampering_with_proposals_and_messages(self):
        shift = self._shift(1, 8)
        proposal = self._make_proposal(shift, arguments={"hours": 6, "reason": "x"})
        message = self.env["hr.attendance.chat.message"].sudo().create({
            "user_id": self.captain.id,
            "role": "assistant",
            "body": "hello",
            "proposal_id": proposal.id,
        })
        with self.assertRaises(AccessError):
            proposal.with_user(self.captain).write({"argument_json": '{"hours": 99}'})
        with self.assertRaises(AccessError):
            proposal.with_user(self.captain).unlink()
        with self.assertRaises(AccessError):
            message.with_user(self.captain).write({"body": "tampered"})
        with self.assertRaises(AccessError):
            message.with_user(self.captain).unlink()
        self.assertEqual(message.with_user(self.captain).body, "hello")
        with self.assertRaises(AccessError):
            proposal.with_user(self.captain_b).read(["summary_vi"])

    def test_proposal_wrong_user_dismiss_expire_and_confirm_twice(self):
        shift = self._shift(1, 8)
        proposal = self._make_proposal(
            shift, arguments={"hours": 6, "reason": "Về sớm"}
        )
        chatbot = self._chatbot(self.captain)
        with self.assertRaises(AccessError):
            self._chatbot(self.captain_b).confirm_proposal(proposal.id)
        with self.assertRaises(UserError):
            self._chatbot(self.captain_b).dismiss_proposal(proposal.id)

        dismissed = self._make_proposal(shift, arguments={"hours": 6, "reason": "x"})
        chatbot.dismiss_proposal(dismissed.id)
        self.assertEqual(dismissed.state, "dismissed")
        with self.assertRaises(UserError):
            chatbot.confirm_proposal(dismissed.id)

        expired = self._make_proposal(shift, arguments={"hours": 6, "reason": "x"})
        expired.sudo().write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        with self.assertRaisesRegex(UserError, "expired"):
            chatbot.confirm_proposal(expired.id)

        ok = self._make_proposal(shift, arguments={"hours": 6, "reason": "Về sớm"})
        chatbot.confirm_proposal(ok.id)
        self.assertEqual(ok.state, "confirmed")
        with self.assertRaises(UserError):
            chatbot.confirm_proposal(ok.id)

    def test_confirm_failure_keeps_pending_and_rolls_back_action(self):
        shift = self._shift(1, 8)
        proposal = self._make_proposal(
            shift, arguments={"hours": 6, "reason": "Về sớm"}
        )
        shift.with_user(self.officer).action_close_session()
        before_decision_count = self.env["hr.attendance.hour.decision"].sudo().search_count([
            ("attendance_id", "=", shift.id)
        ])
        self._chatbot(self.captain).confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "pending")
        self.assertTrue(proposal.error_message)
        self.assertAlmostEqual(shift.payroll_regular_hours, 8.0, places=4)
        after_decision_count = self.env["hr.attendance.hour.decision"].sudo().search_count([
            ("attendance_id", "=", shift.id)
        ])
        self.assertEqual(before_decision_count, after_decision_count)

    def test_invalid_or_tampered_proposal_arguments_keep_pending(self):
        shift = self._shift(1, 8)
        proposal = self._make_proposal(
            shift,
            method="action_set_recognized_hours",
            arguments={"hours": "not-a-number", "reason": "x"},
        )
        self._chatbot(self.captain).confirm_proposal(proposal.id)
        self.assertEqual(proposal.state, "pending")
        self.assertTrue(proposal.error_message)

        proposal2 = self._make_proposal(
            shift,
            method="action_set_recognized_hours",
            arguments={"hours": 6},
        )
        self._chatbot(self.captain).confirm_proposal(proposal2.id)
        self.assertEqual(proposal2.state, "pending")
        self.assertTrue(proposal2.error_message)

    # -- history / retention ---------------------------------------------
    def test_history_returns_latest_40_messages(self):
        Message = self.env["hr.attendance.chat.message"].sudo()
        for index in range(1, 46):
            Message.create({
                "user_id": self.captain.id,
                "role": "user" if index % 2 else "assistant",
                "body": f"msg-{index}",
            })
        result = self._chatbot(self.captain).chat_history()
        bodies = [line["body"] for line in result["messages"]]
        self.assertEqual(len(bodies), 40)
        self.assertEqual(bodies[0], "msg-6")
        self.assertEqual(bodies[-1], "msg-45")

    def test_cron_expires_and_prunes_old_records(self):
        old_time = fields.Datetime.now() - timedelta(days=100)
        shift = self._shift(1, 8)
        old_proposal = self._make_proposal(shift, arguments={"hours": 6, "reason": "x"})
        old_message = self.env["hr.attendance.chat.message"].sudo().create({
            "user_id": self.captain.id,
            "role": "user",
            "body": "old",
        })
        stale_proposal = self._make_proposal(shift, arguments={"hours": 6, "reason": "x"})
        stale_proposal.sudo().write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        self.env.cr.execute(
            "UPDATE hr_attendance_chat_proposal SET create_date = %s WHERE id = %s",
            (old_time, old_proposal.id),
        )
        self.env.cr.execute(
            "UPDATE hr_attendance_chat_message SET create_date = %s WHERE id = %s",
            (old_time, old_message.id),
        )
        self.env["hr.attendance.chat.message"].sudo()._cron_maintenance()
        self.assertFalse(old_proposal.exists())
        self.assertFalse(old_message.exists())
        self.assertEqual(stale_proposal.state, "expired")

    # -- LLM loop --------------------------------------------------------
    def test_chat_send_tool_loop_and_malformed_arguments(self):
        shift = self._shift(1, 8)
        first = _litellm_reply({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "search_attendances",
                    "arguments": json.dumps({"employee_query": "KV-CHAT-001"}),
                },
            }],
        })
        second = _litellm_reply({
            "role": "assistant",
            "content": "Ca của nhân viên đã tìm thấy.",
            "tool_calls": [{
                "id": "call_2",
                "type": "function",
                "function": {
                    "name": "get_attendance_detail",
                    "arguments": "{broken json",
                },
            }],
        })
        third = _litellm_reply({
            "role": "assistant",
            "content": "Đã kiểm tra xong.",
        })
        with patch(MODEL_PATH + ".requests.post", side_effect=[first, second, third]) as post:
            result = self._chatbot(self.captain).chat_send("Tìm ca hôm qua")
        self.assertEqual(post.call_count, 3)
        messages = result["messages"]
        self.assertEqual(messages[-2]["body"], "Tìm ca hôm qua")
        self.assertEqual(messages[-1]["body"], "Đã kiểm tra xong.")
        third_payload = post.call_args_list[2].kwargs["json"]["messages"]
        tool_contents = [line["content"] for line in third_payload if line.get("role") == "tool"]
        self.assertTrue(any("attendances" in body for body in tool_contents))
        self.assertTrue(any("Invalid tool arguments" in body for body in tool_contents))
        self.assertTrue(shift.exists())

    def test_chat_send_creates_multiple_linked_proposals(self):
        first_shift = self._shift(1, 8)
        second_shift = self._shift(2, 8, day_shift=False)
        proposal_reply = _litellm_reply({
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_a",
                    "type": "function",
                    "function": {
                        "name": "propose_set_recognized_hours",
                        "arguments": json.dumps({
                            "attendance_id": first_shift.id,
                            "hours": 7,
                            "reason": "Lý do 1",
                        }),
                    },
                },
                {
                    "id": "call_b",
                    "type": "function",
                    "function": {
                        "name": "propose_set_recognized_hours",
                        "arguments": json.dumps({
                            "attendance_id": second_shift.id,
                            "hours": 6,
                            "reason": "Lý do 2",
                        }),
                    },
                },
            ],
        })
        final = _litellm_reply({"role": "assistant", "content": "Có hai đề xuất."})
        with patch(MODEL_PATH + ".requests.post", side_effect=[proposal_reply, final]):
            result = self._chatbot(self.captain).chat_send("Sửa hai ca")
        self.assertEqual(len(result["pending_proposals"]), 2)
        linked = [m for m in result["messages"] if m.get("proposal")]
        self.assertEqual(len(linked), 2)
        linked_ids = {m["proposal"]["id"] for m in linked}
        self.assertEqual(linked_ids, {p["id"] for p in result["pending_proposals"]})

    def test_chat_send_max_rounds_and_litellm_errors(self):
        loop_reply = _litellm_reply({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_loop",
                "type": "function",
                "function": {
                    "name": "search_attendances",
                    "arguments": json.dumps({"limit": 1}),
                },
            }],
        })
        with patch(MODEL_PATH + ".requests.post", return_value=loop_reply) as post:
            with self.assertRaises(UserError):
                self._chatbot(self.captain).chat_send("loop")
        self.assertEqual(post.call_count, 4)

        with patch(
            MODEL_PATH + ".requests.post",
            side_effect=requests.exceptions.ConnectionError("down"),
        ):
            with self.assertRaises(UserError):
                self._chatbot(self.captain).chat_send("down")
        with patch(
            MODEL_PATH + ".requests.post",
            return_value=_FakeResponse({}),
        ):
            with self.assertRaises(UserError):
                self._chatbot(self.captain).chat_send("empty")

    def test_chat_send_rejects_empty_and_too_long(self):
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send("   ")
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send("x" * 5000)
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send(None)
