# -*- coding: utf-8 -*-

from odoo import fields, models


class HrAttendanceChatProposal(models.Model):
    _name = "hr.attendance.chat.proposal"
    _description = "Pending attendance write proposed in chat"
    _order = "id desc"

    user_id = fields.Many2one(
        "res.users",
        required=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.uid,
    )
    task_id = fields.Char(index=True)
    platform_proposal_id = fields.Char(index=True)
    action_type = fields.Char()
    summary_vi = fields.Text(
        string="Vietnamese summary",
        required=True,
        help="What the user sees before confirming.",
    )
    request_text = fields.Text()
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("processing", "Processing"),
            ("confirmed", "Confirmed"),
            ("dismissed", "Dismissed"),
            ("expired", "Expired"),
        ],
        default="pending",
        required=True,
        index=True,
    )
    expires_at = fields.Datetime(required=True, index=True)
    confirmed_at = fields.Datetime(readonly=True)
    error_message = fields.Text(readonly=True)
