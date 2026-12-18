# -*- coding: utf-8 -*-

from odoo import http
from odoo.http import request


class AttendanceChatbotController(http.Controller):
    def _chatbot(self):
        return request.env["hr.attendance.chatbot"]

    @http.route(
        "/attendance_chatbot/status",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def status(self):
        return self._chatbot().session_status()

    @http.route(
        "/attendance_chatbot/history",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def history(self):
        return self._chatbot().chat_history()

    @http.route(
        "/attendance_chatbot/clear",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def clear(self):
        return self._chatbot().clear_messages()

    @http.route(
        "/attendance_chatbot/message",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def message(self, text=False):
        return self._chatbot().chat_send(text)

    @http.route(
        "/attendance_chatbot/confirm",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def confirm(self, proposal_id=False):
        return self._chatbot().confirm_proposal(proposal_id)

    @http.route(
        "/attendance_chatbot/dismiss",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def dismiss(self, proposal_id=False):
        return self._chatbot().dismiss_proposal(proposal_id)
