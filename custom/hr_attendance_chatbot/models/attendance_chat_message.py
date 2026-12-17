# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import api, fields, models


class HrAttendanceChatMessage(models.Model):
    _name = "hr.attendance.chat.message"
    _description = "Attendance chatbot transcript line"
    _order = "id asc"

    user_id = fields.Many2one(
        "res.users",
        string="User",
        required=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.uid,
    )
    role = fields.Selection(
        [
            ("user", "User"),
            ("assistant", "Assistant"),
        ],
        required=True,
    )
    body = fields.Text(required=True)
    proposal_id = fields.Many2one(
        "hr.attendance.chat.proposal",
        string="Linked proposal",
        ondelete="set null",
    )

    @api.model
    def _cron_maintenance(self):
        """Expire stale proposals and prune old transcripts for every user."""
        now = fields.Datetime.now()
        Proposal = self.env["hr.attendance.chat.proposal"].sudo()
        Proposal.search([
            ("state", "=", "pending"),
            ("expires_at", "<", now),
        ]).write({"state": "expired"})
        raw_days = self.env["ir.config_parameter"].sudo().get_param(
            "hr_attendance_chatbot.retention_days", "90"
        )
        try:
            days = int(raw_days or 90)
        except (TypeError, ValueError):
            days = 90
        if days > 0:
            cutoff = now - timedelta(days=days)
            Proposal.search([("create_date", "<", cutoff)]).unlink()
            self.sudo().search([("create_date", "<", cutoff)]).unlink()
        return True
