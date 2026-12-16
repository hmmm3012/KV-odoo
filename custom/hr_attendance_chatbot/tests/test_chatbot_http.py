# -*- coding: utf-8 -*-

import json
import re

from odoo.tests.common import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestAttendanceChatbotHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.captain = new_test_user(
            cls.env,
            login="chatbot_http_captain",
            password="chatbot-http-pass",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.internal = new_test_user(
            cls.env,
            login="chatbot_http_internal",
            password="chatbot-http-pass",
            groups="base.group_user",
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.litellm_base_url", "http://litellm.test"
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr_attendance_chatbot.litellm_model", "test-model"
        )

    def test_session_info_includes_chatbot_status(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        response = self.url_open("/web")
        self.assertEqual(response.status_code, 200)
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

    def test_jsonrpc_routes_for_captain(self):
        self.authenticate(self.captain.login, "chatbot-http-pass")
        status = self.make_jsonrpc_request("/attendance_chatbot/status", {})
        self.assertTrue(status["eligible"])
        self.assertTrue(status["enabled"])

        history = self.make_jsonrpc_request("/attendance_chatbot/history", {})
        self.assertEqual(history["messages"], [])
        self.assertEqual(history["pending_proposals"], [])

        # Empty message is rejected with a UserError propagated over jsonrpc.
        with self.assertRaises(Exception) as ctx:
            self.make_jsonrpc_request("/attendance_chatbot/message", {"text": "  "})
        self.assertIn("UserError", str(ctx.exception) + str(getattr(ctx.exception, "message", "")))

        with self.assertRaises(Exception) as ctx:
            self.make_jsonrpc_request("/attendance_chatbot/confirm", {"proposal_id": 999999})
        self.assertIn("error", str(ctx.exception).lower() + str(getattr(ctx.exception, "message", "")).lower())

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
