# -*- coding: utf-8 -*-

import logging
import os
from datetime import timedelta

import requests
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

ICP_BASE = "hr_attendance_chatbot.platform_base_url"
ICP_CHANNEL_SECRET = "hr_attendance_chatbot.platform_channel_secret"
ENV_BASE = "ODOO_PLATFORM_BASE_URL"
ENV_CHANNEL_SECRET = "ODOO_WEB_CHANNEL_SECRET"
PLATFORM_PATH = "/api/v1/platform/channels/odoo-web/invoke"
CHANNEL_SECRET_HEADER = "X-Channel-Secret"
PLATFORM_CAPABILITY = "odoo.chat"
PROPOSAL_TTL_MINUTES = 30
MAX_MESSAGE_CHARS = 4000
PLATFORM_TIMEOUT = (5, 35)
HISTORY_LIMIT = 40


class PlatformChannelError(Exception):
    def __init__(self, message, status=None, envelope=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.envelope = envelope if isinstance(envelope, dict) else {}


class HrAttendanceChatbot(models.AbstractModel):
    _name = "hr.attendance.chatbot"
    _description = "Attendance chatbot (Platform channel, server-side)"

    def _icp(self):
        return self.env["ir.config_parameter"].sudo()

    @api.model
    def _env(self, name):
        return (os.environ.get(name) or "").strip()

    @api.model
    def _platform_base_url(self):
        value = self._env(ENV_BASE) or self._icp().get_param(ICP_BASE) or ""
        return value.strip().rstrip("/")

    @api.model
    def _platform_channel_secret(self):
        return self._env(ENV_CHANNEL_SECRET) or (
            self._icp().get_param(ICP_CHANNEL_SECRET) or ""
        ).strip()

    @api.model
    def _user_is_eligible(self):
        user = self.env.user
        return user.has_group("hr_attendance_chatbot.group_web_chat") and (
            user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
        )

    @api.model
    def _bot_is_configured(self):
        return bool(self._platform_base_url() and self._platform_channel_secret())

    @api.model
    def session_status(self):
        eligible = self._user_is_eligible()
        configured = eligible and self._bot_is_configured()
        reason = ""
        if not eligible:
            reason = "Trợ lý chỉ dành cho đội trưởng và nhân sự chấm công được cấp quyền."
        elif not configured:
            reason = "Trợ lý chưa được cấu hình trên máy chủ (thiếu URL hoặc secret nền tảng)."
        return {
            "eligible": eligible,
            "enabled": eligible and configured,
            "offline_reason": reason,
        }

    @api.model
    def _check_chat_access(self):
        if not self._user_is_eligible():
            raise AccessError(self.env._("You cannot use the attendance assistant."))
        if not self._bot_is_configured():
            raise UserError(self.env._(
                "The attendance assistant is not configured on the server."
            ))

    @api.model
    def _platform_config(self):
        base = self._platform_base_url()
        secret = self._platform_channel_secret()
        if not base or not secret:
            raise UserError(self.env._(
                "The platform base URL and channel secret must be set on the server."
            ))
        return base, secret

    @api.model
    def _error_message(self, data):
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                message = error.get("message")
                if isinstance(message, str) and message.strip():
                    return message.strip()
            message = data.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()
        return ""

    @api.model
    def _platform_post(self, payload):
        base, secret = self._platform_config()
        url = f"{base}{PLATFORM_PATH}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            CHANNEL_SECRET_HEADER: secret,
        }
        try:
            response = requests.post(
                url, headers=headers, json=payload, timeout=PLATFORM_TIMEOUT
            )
        except requests.RequestException as exc:
            _logger.warning(
                "Platform channel request failed: %s", exc.__class__.__name__
            )
            raise PlatformChannelError(self.env._(
                "Cannot reach the platform channel on the server."
            )) from exc
        try:
            data = response.json()
        except ValueError:
            data = None
        status_code = getattr(response, "status_code", None)
        if not isinstance(status_code, int):
            status_code = 200
        if status_code >= 400:
            message = self._error_message(data) or self.env._(
                "The platform channel request failed."
            )
            raise PlatformChannelError(message, status_code, data)
        if not isinstance(data, dict):
            raise PlatformChannelError(self.env._(
                "Platform channel returned an invalid response."
            ), status_code)
        if data.get("status") == "failed":
            message = self._error_message(data) or self.env._(
                "The assistant request failed."
            )
            raise PlatformChannelError(message, status_code, data)
        return data

    @api.model
    def _request_payload(self, text, extra=None):
        payload = {
            "odoo_uid": self.env.uid,
            "capability": PLATFORM_CAPABILITY,
            "messages": [{"role": "user", "content": text}],
        }
        if extra:
            payload.update(extra)
        return payload

    @api.model
    def _coerce_id(self, value, label="id"):
        if isinstance(value, bool) or value is None:
            raise ValueError(self.env._("Invalid %(label)s.", label=label))
        try:
            record_id = int(value)
        except (TypeError, ValueError):
            raise ValueError(self.env._("Invalid %(label)s.", label=label)) from None
        if record_id <= 0:
            raise ValueError(self.env._("Invalid %(label)s.", label=label))
        return record_id

    @api.model
    def _result_text(self, envelope):
        result = envelope.get("result")
        if not isinstance(result, dict):
            return ""
        text = result.get("text")
        return text.strip() if isinstance(text, str) else ""

    @api.model
    def _append_assistant_message(self, body, proposal_id=None):
        values = {
            "user_id": self.env.uid,
            "role": "assistant",
            "body": body,
        }
        if proposal_id:
            values["proposal_id"] = proposal_id
        return self.env["hr.attendance.chat.message"].sudo().create(values)

    @api.model
    def _record_envelope(self, envelope, request_text=""):
        Proposal = self.env["hr.attendance.chat.proposal"].sudo()
        result = envelope.get("result")
        if not isinstance(result, dict):
            result = {}
        proposals = result.get("proposals")
        if not isinstance(proposals, list):
            proposals = []
        task_id = envelope.get("task_id")
        task_id = task_id if isinstance(task_id, str) else ""
        expires_at = fields.Datetime.now() + timedelta(minutes=PROPOSAL_TTL_MINUTES)
        created_ids = []
        summaries = []
        for item in proposals:
            if not isinstance(item, dict):
                continue
            platform_id = item.get("id")
            if not isinstance(platform_id, str) or not platform_id:
                continue
            summary = item.get("summary")
            summary = summary.strip() if isinstance(summary, str) else ""
            action_type = item.get("action_type")
            action_type = action_type if isinstance(action_type, str) else ""
            proposal = Proposal.create({
                "user_id": self.env.uid,
                "task_id": task_id,
                "platform_proposal_id": platform_id,
                "action_type": action_type,
                "summary_vi": summary or platform_id,
                "request_text": request_text,
                "state": "pending",
                "expires_at": expires_at,
            })
            created_ids.append(proposal.id)
            summaries.append(summary or platform_id)
        text = self._result_text(envelope)
        if not text and summaries:
            text = "\n\n".join(summaries)
        if not text:
            text = self.env._("Đã xong.")
        if created_ids:
            for index, proposal_id in enumerate(created_ids):
                body = text if index == 0 else summaries[index]
                self._append_assistant_message(body, proposal_id=proposal_id)
        else:
            self._append_assistant_message(text)
        return envelope

    @api.model
    def chat_send(self, text):
        self._check_chat_access()
        if not isinstance(text, str):
            raise UserError(self.env._("Message cannot be empty."))
        text = text.strip()
        if not text:
            raise UserError(self.env._("Message cannot be empty."))
        if len(text) > MAX_MESSAGE_CHARS:
            raise UserError(self.env._("Message is too long."))
        self.env["hr.attendance.chat.message"].sudo().create({
            "user_id": self.env.uid,
            "role": "user",
            "body": text,
        })
        try:
            envelope = self._platform_post(self._request_payload(text))
        except PlatformChannelError as exc:
            raise UserError(exc.message) from exc
        self._record_envelope(envelope, request_text=text)
        return self.chat_history()

    @api.model
    def chat_history(self):
        self._check_chat_access()
        self._expire_old_proposals()
        Message = self.env["hr.attendance.chat.message"]
        Proposal = self.env["hr.attendance.chat.proposal"]
        messages = Message.search(
            [("user_id", "=", self.env.uid)], limit=HISTORY_LIMIT, order="id desc"
        )
        messages = Message.browse([line.id for line in reversed(messages)])
        pending = Proposal.search([
            ("user_id", "=", self.env.uid),
            ("state", "=", "pending"),
            ("task_id", "!=", False),
            ("platform_proposal_id", "!=", False),
        ], order="id asc")
        proposal_by_id = {p.id: p for p in pending}
        items = []
        for line in messages:
            item = {
                "id": line.id,
                "role": line.role,
                "body": line.body,
                "proposal": False,
            }
            pid = line.proposal_id.id
            if pid and pid in proposal_by_id:
                proposal = proposal_by_id[pid]
                item["proposal"] = {
                    "id": proposal.id,
                    "summary_vi": proposal.summary_vi,
                    "method": proposal.action_type or False,
                    "state": proposal.state,
                    "expires_at": fields.Datetime.to_string(proposal.expires_at),
                }
            items.append(item)
        return {
            "messages": items,
            "pending_proposals": [
                {
                    "id": p.id,
                    "summary_vi": p.summary_vi,
                    "method": p.action_type or False,
                    "state": p.state,
                    "expires_at": fields.Datetime.to_string(p.expires_at),
                }
                for p in pending
            ],
        }

    @api.model
    def clear_messages(self):
        self._check_chat_access()
        self.env["hr.attendance.chat.message"].sudo().search([
            ("user_id", "=", self.env.uid),
        ]).unlink()
        return self.chat_history()

    @api.model
    def _expire_old_proposals(self):
        now = fields.Datetime.now()
        stale = self.env["hr.attendance.chat.proposal"].sudo().search([
            ("user_id", "=", self.env.uid),
            ("state", "=", "pending"),
            "|",
            ("expires_at", "<", now),
            ("task_id", "=", False),
        ])
        if stale:
            stale.write({"state": "expired"})

    @api.model
    def _load_proposal(self, proposal_id):
        try:
            pid = self._coerce_id(proposal_id, "proposal_id")
        except ValueError as exc:
            raise UserError(str(exc)) from None
        proposal = self.env["hr.attendance.chat.proposal"].sudo().browse(pid)
        if not proposal.exists() or proposal.user_id.id != self.env.uid:
            raise AccessError(self.env._("Proposal not found."))
        return proposal

    @api.model
    def _check_pending_proposal(self, proposal):
        if proposal.state == "expired":
            raise UserError(self.env._("This proposal has expired."))
        if proposal.state != "pending":
            raise UserError(self.env._("This proposal is no longer pending."))
        if proposal.expires_at and proposal.expires_at < fields.Datetime.now():
            proposal.write({"state": "expired"})
            raise UserError(self.env._("This proposal has expired."))
        if not proposal.task_id or not proposal.platform_proposal_id:
            raise UserError(self.env._(
                "This proposal is not linked to a platform task."
            ))

    @api.model
    def confirm_proposal(self, proposal_id):
        self._check_chat_access()
        self._expire_old_proposals()
        proposal = self._load_proposal(proposal_id)
        self._check_pending_proposal(proposal)
        text = (proposal.request_text or "").strip() or self.env._("Xác nhận đề xuất.")
        payload = self._request_payload(text, {
            "task_id": proposal.task_id,
            "approval": {
                "decision": "confirm",
                "proposal_ids": [proposal.platform_proposal_id],
            },
            "metadata": {
                "idempotency_key": (
                    f"odoo-web-confirm:{proposal.task_id}:"
                    f"{proposal.platform_proposal_id}"
                ),
            },
        })
        try:
            envelope = self._platform_post(payload)
        except PlatformChannelError as exc:
            proposal.write({"error_message": exc.message})
            self._append_assistant_message(exc.message, proposal_id=proposal.id)
            return self.chat_history()
        if envelope.get("status") != "completed":
            message = self._result_text(envelope) or self.env._(
                "The platform did not confirm this proposal."
            )
            proposal.write({"error_message": message})
            self._append_assistant_message(message, proposal_id=proposal.id)
            return self.chat_history()
        proposal.write({
            "state": "confirmed",
            "confirmed_at": fields.Datetime.now(),
            "error_message": False,
        })
        message = self._result_text(envelope) or self.env._(
            "Đã xác nhận và ghi thay đổi thành công."
        )
        self._append_assistant_message(message, proposal_id=proposal.id)
        return self.chat_history()

    @api.model
    def dismiss_proposal(self, proposal_id):
        self._check_chat_access()
        proposal = self._load_proposal(proposal_id)
        if proposal.state != "pending":
            return self.chat_history()
        self._expire_old_proposals()
        self._check_pending_proposal(proposal)
        text = (proposal.request_text or "").strip() or self.env._("Hủy đề xuất.")
        payload = self._request_payload(text, {
            "task_id": proposal.task_id,
            "approval": {
                "decision": "dismiss",
                "proposal_ids": [proposal.platform_proposal_id],
            },
        })
        try:
            envelope = self._platform_post(payload)
        except PlatformChannelError as exc:
            proposal.write({"error_message": exc.message})
            self._append_assistant_message(exc.message, proposal_id=proposal.id)
            return self.chat_history()
        if envelope.get("status") != "cancelled":
            message = self._result_text(envelope) or self.env._(
                "The platform did not cancel this proposal."
            )
            proposal.write({"error_message": message})
            self._append_assistant_message(message, proposal_id=proposal.id)
            return self.chat_history()
        proposal.write({"state": "dismissed", "error_message": False})
        message = self._result_text(envelope) or self.env._(
            "Đã hủy. Không ghi dữ liệu."
        )
        self._append_assistant_message(message, proposal_id=proposal.id)
        return self.chat_history()
