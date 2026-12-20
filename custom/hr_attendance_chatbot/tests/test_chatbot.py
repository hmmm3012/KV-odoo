# -*- coding: utf-8 -*-

from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

MODEL_PATH = "odoo.addons.hr_attendance_chatbot.models.attendance_chatbot"
PLATFORM_URL = "http://platform.test"
CHANNEL_SECRET = "test-channel-secret"
WEB_CHAT = "hr_attendance_chatbot.group_web_chat"


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def _completed(text):
    return {
        "request_id": "req-1",
        "task_id": "task-1",
        "status": "completed",
        "result": {"text": text, "tools_used": ["lookupAttendanceShift"], "proposals": []},
        "error": None,
    }


def _requires_approval(task_id="task-1", proposals=None):
    if proposals is None:
        proposals = [{
            "id": "prop-1",
            "action_type": "attendance.set_recognized_hours",
            "summary": "Giảm giờ công thường của Nguyễn Văn A ngày 17/12.",
        }]
    return {
        "request_id": "req-1",
        "task_id": task_id,
        "status": "requires_approval",
        "result": {"text": "Cần xác nhận trước khi ghi.", "proposals": proposals},
        "error": None,
    }


@tagged("post_install", "-at_install")
class TestAttendanceChatbot(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.captain = new_test_user(
            cls.env,
            login="chatbot_model_captain",
            password="chatbot-pass",
            groups=f"hr_attendance_portal.group_hr_attendance_site_captain,{WEB_CHAT}",
        )
        cls.captain_b = new_test_user(
            cls.env,
            login="chatbot_model_captain_b",
            password="chatbot-pass",
            groups=f"hr_attendance_portal.group_hr_attendance_site_captain,{WEB_CHAT}",
        )
        cls.officer = new_test_user(
            cls.env,
            login="chatbot_model_officer",
            password="chatbot-pass",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.internal = new_test_user(
            cls.env,
            login="chatbot_model_internal",
            password="chatbot-pass",
            groups="base.group_user",
        )

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("hr_attendance_chatbot.platform_base_url", PLATFORM_URL)
        icp.set_param("hr_attendance_chatbot.platform_channel_secret", CHANNEL_SECRET)
        icp.set_param("hr_attendance_chatbot.retention_days", "90")

    def _chatbot(self, user=None):
        model = self.env["hr.attendance.chatbot"]
        return model.with_user(user) if user else model

    def _platform_call(self, mock_post, index=0):
        return mock_post.call_args_list[index]

    def _assert_platform_call(self, call, payload):
        args, kwargs = call
        self.assertEqual(args[0], f"{PLATFORM_URL}/api/v1/platform/channels/odoo-web/invoke")
        self.assertNotIn("litellm", args[0].lower())
        self.assertEqual(kwargs["headers"]["X-Channel-Secret"], CHANNEL_SECRET)
        self.assertEqual(kwargs["json"], payload)

    # -- eligibility / configuration ------------------------------------
    def test_permission_is_independent_of_attendance_role(self):
        group = self.env.ref(WEB_CHAT)
        self.assertFalse(group.implied_ids)
        self.assertFalse(group.implied_by_ids)
        self.assertFalse(self._chatbot(self.officer).session_status()["eligible"])
        with self.assertRaises(AccessError):
            self._chatbot(self.officer).chat_history()
        self.officer.write({"group_ids": [Command.link(group.id)]})
        self.assertTrue(self._chatbot(self.officer).session_status()["enabled"])
        self.internal.write({"group_ids": [Command.link(group.id)]})
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).chat_history()

    def test_revoke_blocks_model_calls_and_direct_reads_before_side_effects(self):
        bot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post", return_value=_FakeResponse(_requires_approval())):
            history = bot.chat_send("test")
        pid = history["pending_proposals"][0]["id"]
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(pid)
        messages = self.env["hr.attendance.chat.message"].sudo().search([
            ("user_id", "=", self.captain.id),
        ])
        for records in (messages, proposal):
            self.assertTrue(records.with_user(self.captain).read(["id"]))
        proposal.expires_at = fields.Datetime.now() - timedelta(minutes=1)
        self.captain.write({"group_ids": [Command.unlink(self.env.ref(WEB_CHAT).id)]})
        self.assertFalse(bot.session_status()["eligible"])
        with patch(MODEL_PATH + ".requests.post") as post:
            for method, args in (
                (bot.chat_history, ()), (bot.chat_send, ("hello",)), (bot.clear_messages, ()),
                (bot.confirm_proposal, (pid,)), (bot.dismiss_proposal, (pid,)),
            ):
                with self.subTest(method=method.__name__), self.assertRaises(AccessError):
                    method(*args)
            post.assert_not_called()
        self.assertEqual(proposal.state, "pending")
        self.assertEqual(messages.search([("user_id", "=", self.captain.id)]), messages)
        for records in (messages, proposal):
            denied = records.with_user(self.captain)
            self.assertFalse(denied.search([("id", "in", records.ids)]))
            with self.assertRaises(AccessError):
                denied.read(["user_id"])

    def test_session_status_uses_platform_configuration_and_hides_secret(self):
        status = self._chatbot(self.captain).session_status()
        self.assertTrue(status["eligible"])
        self.assertTrue(status["enabled"])
        self.assertNotIn(CHANNEL_SECRET, str(status))
        self.assertNotIn(PLATFORM_URL, str(status))

        self.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.platform_base_url", ""
        )
        captain_status = self._chatbot(self.captain).session_status()
        self.assertTrue(captain_status["eligible"])
        self.assertFalse(captain_status["enabled"])
        self.assertIn("chưa được cấu hình", captain_status["offline_reason"])

        internal_status = self._chatbot(self.internal).session_status()
        self.assertFalse(internal_status["eligible"])
        self.assertFalse(internal_status["enabled"])
        self.assertIn("đội trưởng", internal_status["offline_reason"])

    def test_internal_user_cannot_use_chat(self):
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).chat_history()
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).chat_send("hello")
        with self.assertRaises(AccessError):
            self._chatbot(self.internal).clear_messages()

    # -- chat_send ------------------------------------------------------
    def test_chat_send_posts_to_platform_and_never_calls_litellm_or_attendance(self):
        chatbot = self._chatbot(self.captain)
        self.assertFalse(hasattr(chatbot, "_call_litellm"))
        envelope = _completed("Ca ngày của Nguyễn Văn A ngày 17/12.")
        with patch(MODEL_PATH + ".requests.post", return_value=_FakeResponse(envelope)) as post, \
                patch.object(type(self.env["hr.attendance"]), "action_set_recognized_hours",
                             side_effect=AssertionError("must not call attendance method")):
            history = chatbot.chat_send("Xem ca của Nguyễn Văn A ngày 17/12.")
        self.assertEqual(post.call_count, 1)
        self._assert_platform_call(post.call_args_list[0], {
            "odoo_uid": self.captain.id,
            "capability": "odoo.chat",
            "messages": [{"role": "user", "content": "Xem ca của Nguyễn Văn A ngày 17/12."}],
        })
        bodies = [line["body"] for line in history["messages"]]
        self.assertEqual(bodies[-2], "Xem ca của Nguyễn Văn A ngày 17/12.")
        self.assertEqual(bodies[-1], "Ca ngày của Nguyễn Văn A ngày 17/12.")
        self.assertEqual(history["pending_proposals"], [])
        self.assertNotIn(CHANNEL_SECRET, str(history))

    def test_chat_send_maps_requires_approval_to_pending_affordance(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())) as post:
            history = chatbot.chat_send("Giảm giờ công thường của Nguyễn Văn A ngày 17/12.")
        self.assertEqual(post.call_count, 1)
        pending = history["pending_proposals"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["summary_vi"],
                         "Giảm giờ công thường của Nguyễn Văn A ngày 17/12.")
        self.assertEqual(pending[0]["method"], "attendance.set_recognized_hours")
        self.assertEqual(pending[0]["state"], "pending")
        assistant = history["messages"][-1]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(assistant["body"], "Cần xác nhận trước khi ghi.")
        self.assertTrue(assistant["proposal"])
        self.assertEqual(assistant["proposal"]["id"], pending[0]["id"])
        local = self.env["hr.attendance.chat.proposal"].sudo().browse(pending[0]["id"])
        self.assertEqual(local.task_id, "task-1")
        self.assertEqual(local.platform_proposal_id, "prop-1")

    def test_chat_send_maps_multiple_proposals_to_multiple_affordances(self):
        proposals = [
            {"id": "prop-1", "action_type": "attendance.set_recognized_hours", "summary": "Đề xuất 1."},
            {"id": "prop-2", "action_type": "kpi.score_set", "summary": "Đề xuất 2."},
        ]
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval(proposals=proposals))):
            history = self._chatbot(self.captain).chat_send("Làm hai việc.")
        self.assertEqual(len(history["pending_proposals"]), 2)
        assistant = [line for line in history["messages"] if line["role"] == "assistant"]
        self.assertEqual(len(assistant), 1)
        self.assertEqual(assistant[0]["body"], "Cần xác nhận trước khi ghi.")
        linked = [line for line in history["messages"] if line.get("proposal")]
        self.assertEqual(len(linked), 1)
        self.assertEqual(linked[0]["proposal"]["summary_vi"], "Đề xuất 1.")

    def test_chat_send_platform_failure_raises_user_error_without_secret(self):
        with patch(MODEL_PATH + ".requests.post",
                   side_effect=requests.exceptions.ConnectionError("down")):
            with self.assertRaises(UserError) as ctx:
                self._chatbot(self.captain).chat_send("Xem ca.")
        self.assertIn("platform", str(ctx.exception).lower())
        self.assertNotIn(CHANNEL_SECRET, str(ctx.exception))

    def test_chat_send_rejects_empty_and_too_long(self):
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send("   ")
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send("x" * 5000)
        with self.assertRaises(UserError):
            self._chatbot(self.captain).chat_send(None)

    # -- confirm / dismiss ----------------------------------------------
    def test_confirm_proposal_calls_platform_and_never_calls_attendance_method(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())):
            history = chatbot.chat_send("Giảm giờ công thường của Nguyễn Văn A ngày 17/12.")
        local_id = history["pending_proposals"][0]["id"]
        confirmed_envelope = _completed("Đã ghi giờ công thường.")
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(confirmed_envelope)) as post, \
                patch.object(type(self.env["hr.attendance"]), "action_set_recognized_hours",
                             side_effect=AssertionError("must not call attendance method")):
            result = chatbot.confirm_proposal(local_id)
        self.assertEqual(post.call_count, 1)
        payload = {
            "odoo_uid": self.captain.id,
            "capability": "odoo.chat",
            "messages": [{"role": "user", "content": "Giảm giờ công thường của Nguyễn Văn A ngày 17/12."}],
            "task_id": "task-1",
            "approval": {"decision": "confirm", "proposal_ids": ["prop-1"]},
            "metadata": {"idempotency_key": "odoo-web-confirm:task-1:prop-1"},
        }
        self._assert_platform_call(post.call_args_list[0], payload)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(local_id)
        self.assertEqual(proposal.state, "confirmed")
        self.assertTrue(proposal.confirmed_at)
        self.assertEqual(result["messages"][-1]["body"], "Đã ghi giờ công thường.")
        self.assertEqual(result["pending_proposals"], [])

    def test_dismiss_proposal_calls_platform_and_never_calls_attendance_method(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())):
            history = chatbot.chat_send("Giảm giờ công thường.")
        local_id = history["pending_proposals"][0]["id"]
        cancelled = {
            "request_id": "req-2",
            "task_id": "task-1",
            "status": "cancelled",
            "result": {"text": "Đã hủy. Không ghi chấm công.", "proposals": []},
            "error": None,
        }
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(cancelled)) as post, \
                patch.object(type(self.env["hr.attendance"]), "action_set_recognized_hours",
                             side_effect=AssertionError("must not call attendance method")):
            result = chatbot.dismiss_proposal(local_id)
        self.assertEqual(post.call_count, 1)
        payload = {
            "odoo_uid": self.captain.id,
            "capability": "odoo.chat",
            "messages": [{"role": "user", "content": "Giảm giờ công thường."}],
            "task_id": "task-1",
            "approval": {"decision": "dismiss", "proposal_ids": ["prop-1"]},
        }
        self._assert_platform_call(post.call_args_list[0], payload)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(local_id)
        self.assertEqual(proposal.state, "dismissed")
        self.assertEqual(result["messages"][-1]["body"], "Đã hủy. Không ghi chấm công.")
        self.assertEqual(result["pending_proposals"], [])

    def test_confirm_platform_error_keeps_pending_and_maps_error_text(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())):
            history = chatbot.chat_send("Giảm giờ công thường.")
        local_id = history["pending_proposals"][0]["id"]
        failure = {
            "request_id": "req-2",
            "task_id": "task-1",
            "status": "failed",
            "result": None,
            "error": {"code": "invalid_input", "message": "Proposal has expired."},
        }
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(failure, status_code=400)):
            result = chatbot.confirm_proposal(local_id)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(local_id)
        self.assertEqual(proposal.state, "pending")
        self.assertEqual(proposal.error_message, "Proposal has expired.")
        self.assertEqual(result["messages"][-1]["body"], "Proposal has expired.")
        self.assertEqual(len(result["pending_proposals"]), 1)

    def test_proposal_wrong_user_and_non_pending_checks(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())):
            history = chatbot.chat_send("Giảm giờ công thường.")
        local_id = history["pending_proposals"][0]["id"]
        with self.assertRaises(AccessError):
            self._chatbot(self.captain_b).confirm_proposal(local_id)
        with self.assertRaises(AccessError):
            self._chatbot(self.captain_b).dismiss_proposal(local_id)
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(local_id)
        proposal.write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        with self.assertRaisesRegex(UserError, "expired"):
            chatbot.confirm_proposal(local_id)

    # -- clear messages -------------------------------------------------
    def test_clear_messages_removes_only_current_user_and_keeps_pending_proposal(self):
        chatbot = self._chatbot(self.captain)
        with patch(MODEL_PATH + ".requests.post",
                   return_value=_FakeResponse(_requires_approval())):
            history = chatbot.chat_send("Giảm giờ công thường.")
        proposal_id = history["pending_proposals"][0]["id"]
        Message = self.env["hr.attendance.chat.message"].sudo()
        Message.create({
            "user_id": self.captain_b.id,
            "role": "user",
            "body": "Tin của người khác.",
        })
        self.assertTrue(Message.search([("user_id", "=", self.captain.id)]))

        result = chatbot.clear_messages()

        self.assertFalse(Message.search([("user_id", "=", self.captain.id)]))
        other = Message.search([("user_id", "=", self.captain_b.id)])
        self.assertEqual(len(other), 1)
        self.assertEqual(other.body, "Tin của người khác.")
        self.assertEqual(result["messages"], [])
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(proposal_id)
        self.assertTrue(proposal.exists())
        self.assertEqual(proposal.state, "pending")
        self.assertEqual([p["id"] for p in result["pending_proposals"]], [proposal_id])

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
        proposal = self.env["hr.attendance.chat.proposal"].sudo().create({
            "user_id": self.captain.id,
            "task_id": "task-old",
            "platform_proposal_id": "prop-old",
            "action_type": "attendance.set_recognized_hours",
            "summary_vi": "old proposal",
            "expires_at": fields.Datetime.now() + timedelta(minutes=30),
        })
        old_message = self.env["hr.attendance.chat.message"].sudo().create({
            "user_id": self.captain.id,
            "role": "user",
            "body": "old",
        })
        stale_proposal = self.env["hr.attendance.chat.proposal"].sudo().create({
            "user_id": self.captain.id,
            "task_id": "task-stale",
            "platform_proposal_id": "prop-stale",
            "action_type": "attendance.set_recognized_hours",
            "summary_vi": "stale",
            "expires_at": fields.Datetime.now() - timedelta(minutes=1),
        })
        self.env.cr.execute(
            "UPDATE hr_attendance_chat_proposal SET create_date = %s WHERE id = %s",
            (old_time, proposal.id),
        )
        self.env.cr.execute(
            "UPDATE hr_attendance_chat_message SET create_date = %s WHERE id = %s",
            (old_time, old_message.id),
        )
        self.env["hr.attendance.chat.message"].sudo()._cron_maintenance()
        self.assertFalse(proposal.exists())
        self.assertFalse(old_message.exists())
        self.assertEqual(stale_proposal.state, "expired")
