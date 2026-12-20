# -*- coding: utf-8 -*-

import json
import re
from unittest.mock import patch

from odoo import Command
from odoo.tests.common import HttpCase, JsonRpcException, new_test_user, tagged

MODEL_PATH = "odoo.addons.hr_attendance_chatbot.models.attendance_chatbot"
PLATFORM_URL = "http://platform.test"
CHANNEL_SECRET = "http-channel-secret"


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def _requires_approval(proposal_id):
    return {
        "request_id": "req-1",
        "task_id": "task-http",
        "status": "requires_approval",
        "result": {
            "text": f"Cần xác nhận cho {proposal_id}.",
            "proposals": [{
                "id": proposal_id,
                "action_type": "attendance.set_recognized_hours",
                "summary": f"Đề xuất {proposal_id}.",
            }],
        },
        "error": None,
    }


@tagged("post_install", "-at_install")
class TestAttendanceChatbotHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.captain = new_test_user(
            cls.env,
            login="chatbot_http_captain",
            password="chatbot-http-pass",
            groups="hr_attendance_portal.group_hr_attendance_site_captain,hr_attendance_chatbot.group_web_chat",
        )
        cls.internal = new_test_user(
            cls.env,
            login="chatbot_http_internal",
            password="chatbot-http-pass",
            groups="base.group_user",
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.platform_base_url", PLATFORM_URL
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.platform_channel_secret", CHANNEL_SECRET
        )

    def test_session_info_includes_chatbot_status_and_no_secret(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        response = self.url_open("/web")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(CHANNEL_SECRET, response.text)
        self.assertNotIn(PLATFORM_URL, response.text)
        key = "odoo.__session_info__ = "
        line = next(
            (item for item in response.text.splitlines() if key in item), None
        )
        self.assertIsNotNone(line)
        match = re.match(rf".*{re.escape(key)}(.*);", line)
        self.assertIsNotNone(match)
        info = json.loads(match.group(1))
        payload = info.get("attendance_chatbot")
        self.assertIsInstance(payload, dict)
        self.assertTrue(payload["eligible"])
        self.assertTrue(payload["enabled"])
        self.assertNotIn(CHANNEL_SECRET, str(payload))

    def test_session_info_for_ineligible_internal_user(self):
        self.authenticate(self.internal.login, "chatbot-http-pass")
        response = self.url_open("/web")
        self.assertEqual(response.status_code, 200)
        key = "odoo.__session_info__ = "
        line = next(
            (item for item in response.text.splitlines() if key in item), None
        )
        self.assertIsNotNone(line)
        match = re.match(rf".*{re.escape(key)}(.*);", line)
        payload = json.loads(match.group(1)).get("attendance_chatbot")
        self.assertIsInstance(payload, dict)
        self.assertFalse(payload["eligible"])
        self.assertFalse(payload["enabled"])

    def test_revoked_captain_cannot_use_existing_session(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        self.assertTrue(self.make_jsonrpc_request("/attendance_chatbot/status")["enabled"])
        group = self.env.ref("hr_attendance_chatbot.group_web_chat")
        self.captain.write({"group_ids": [Command.unlink(group.id)]})
        self.assertFalse(self.make_jsonrpc_request("/attendance_chatbot/status")["eligible"])
        with patch(MODEL_PATH + ".requests.post") as post:
            for route, params in (
                ("history", {}), ("clear", {}), ("message", {"text": "test"}),
                ("confirm", {"proposal_id": 1}), ("dismiss", {"proposal_id": 1}),
            ):
                with self.subTest(route=route), self.assertRaises(JsonRpcException) as ctx:
                    self.make_jsonrpc_request(f"/attendance_chatbot/{route}", params)
                self.assertEqual(str(ctx.exception), "odoo.exceptions.AccessError")
            post.assert_not_called()

    def test_web_chat_launcher_and_revocation(self):
        self.captain.password = self.captain.login
        self.browser_js(
            "/odoo",
            """
            document.querySelector('.o_hr_attendance_chat_fab').click();
            requestAnimationFrame(() => requestAnimationFrame(() => {
                if (!document.querySelector('.o_hr_attendance_chat_panel')) {
                    throw new Error('Missing chat panel');
                }
                console.log('test successful');
            }));
            """,
            ready="document.querySelector('.o_hr_attendance_chat_fab') !== null",
            login=self.captain.login,
        )
        bot = self.env["hr.attendance.chatbot"].with_user(self.captain)
        stale_status = bot.session_status()
        self.captain.write({"group_ids": [Command.unlink(self.env.ref(
            "hr_attendance_chatbot.group_web_chat"
        ).id)]})
        with patch.object(type(bot), "chat_history") as history:
            self.browser_js(
                "/odoo",
                """
                if (document.querySelector('.o_hr_attendance_chat_root')) {
                    throw new Error('Chat visible without access');
                }
                console.log('test successful');
                """,
                ready="document.querySelector('.o_main_navbar') !== null",
                login=self.captain.login,
            )
            history.assert_not_called()
        # Simulate a tab bootstrapped immediately before the grant was removed.
        with patch.object(type(bot), "session_status", return_value=stale_status):
            self.browser_js(
                "/odoo",
                "console.log('test successful')",
                ready="""performance.getEntriesByType('resource').some(
                    entry => entry.name.endsWith('/attendance_chatbot/history')
                ) && !document.querySelector('.o_hr_attendance_chat_root')""",
                login=self.captain.login,
            )

    def test_jsonrpc_routes_for_captain(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        status = self.make_jsonrpc_request("/attendance_chatbot/status", {})
        self.assertTrue(status["eligible"])
        self.assertTrue(status["enabled"])

        history = self.make_jsonrpc_request("/attendance_chatbot/history", {})
        self.assertEqual(history["messages"], [])
        self.assertEqual(history["pending_proposals"], [])

        cleared = self.make_jsonrpc_request("/attendance_chatbot/clear", {})
        self.assertEqual(cleared["messages"], [])
        self.assertEqual(cleared["pending_proposals"], [])

        with self.assertRaises(Exception) as ctx:
            self.make_jsonrpc_request("/attendance_chatbot/message", {"text": "  "})
        self.assertIn("UserError", str(ctx.exception) + str(getattr(ctx.exception, "message", "")))

        with self.assertRaises(Exception) as ctx:
            self.make_jsonrpc_request("/attendance_chatbot/confirm", {"proposal_id": 999999})
        self.assertIn("error", str(ctx.exception).lower() + str(getattr(ctx.exception, "message", "")).lower())

    def test_controller_message_confirm_dismiss_call_platform_not_attendance(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        responses = [
            _FakeResponse(_requires_approval("prop-1")),
            _FakeResponse({
                "request_id": "req-2",
                "task_id": "task-http",
                "status": "completed",
                "result": {"text": "Đã ghi giờ công thường.", "proposals": []},
                "error": None,
            }),
            _FakeResponse(_requires_approval("prop-2")),
            _FakeResponse({
                "request_id": "req-4",
                "task_id": "task-http",
                "status": "cancelled",
                "result": {"text": "Đã hủy. Không ghi chấm công.", "proposals": []},
                "error": None,
            }),
        ]
        attendance_cls = type(self.env["hr.attendance"])
        with patch(MODEL_PATH + ".requests.post", side_effect=responses) as post, \
                patch.object(attendance_cls, "action_set_recognized_hours",
                             side_effect=AssertionError("must not call attendance method")), \
                patch.object(attendance_cls, "action_captain_overtime",
                             side_effect=AssertionError("must not call attendance method")):
            result = self.make_jsonrpc_request(
                "/attendance_chatbot/message", {"text": "Giảm giờ công thường."}
            )
            self.assertEqual(post.call_count, 1)
            self.assertEqual(
                post.call_args_list[0].args[0],
                f"{PLATFORM_URL}/api/v1/platform/channels/odoo-web/invoke",
            )
            self.assertNotIn("litellm", post.call_args_list[0].args[0].lower())
            sent = post.call_args_list[0].kwargs["json"]
            self.assertEqual(sent["odoo_uid"], self.captain.id)
            self.assertEqual(sent["capability"], "odoo.chat")
            self.assertEqual(
                sent["messages"], [{"role": "user", "content": "Giảm giờ công thường."}]
            )
            self.assertEqual(
                post.call_args_list[0].kwargs["headers"]["X-Channel-Secret"],
                CHANNEL_SECRET,
            )
            self.assertEqual(result["messages"][-1]["body"], "Cần xác nhận cho prop-1.")
            proposal_id = result["pending_proposals"][0]["id"]

            confirmed = self.make_jsonrpc_request(
                "/attendance_chatbot/confirm", {"proposal_id": proposal_id}
            )
            self.assertEqual(post.call_count, 2)
            confirm_payload = post.call_args_list[1].kwargs["json"]
            self.assertEqual(confirm_payload["task_id"], "task-http")
            self.assertEqual(
                confirm_payload["approval"],
                {"decision": "confirm", "proposal_ids": ["prop-1"]},
            )
            self.assertEqual(confirmed["messages"][-1]["body"], "Đã ghi giờ công thường.")
            self.assertEqual(confirmed["pending_proposals"], [])

            second = self.make_jsonrpc_request(
                "/attendance_chatbot/message", {"text": "Giảm giờ công lần nữa."}
            )
            second_id = second["pending_proposals"][0]["id"]
            dismissed = self.make_jsonrpc_request(
                "/attendance_chatbot/dismiss", {"proposal_id": second_id}
            )
            self.assertEqual(post.call_count, 4)
            dismiss_payload = post.call_args_list[3].kwargs["json"]
            self.assertEqual(dismiss_payload["odoo_uid"], self.captain.id)
            self.assertEqual(dismiss_payload["task_id"], "task-http")
            self.assertEqual(
                dismiss_payload["approval"],
                {"decision": "dismiss", "proposal_ids": ["prop-2"]},
            )
            self.assertEqual(dismissed["messages"][-1]["body"], "Đã hủy. Không ghi chấm công.")
            self.assertEqual(dismissed["pending_proposals"], [])
        self.assertNotIn(CHANNEL_SECRET, str(result))
        self.assertNotIn(CHANNEL_SECRET, str(confirmed))
        self.assertNotIn(CHANNEL_SECRET, str(dismissed))
