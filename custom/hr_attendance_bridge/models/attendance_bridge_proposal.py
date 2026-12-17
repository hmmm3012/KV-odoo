# -*- coding: utf-8 -*-

import json

from odoo import fields, models


class HrAttendanceBridgeProposal(models.Model):
    _name = "hr.attendance.bridge.proposal"
    _description = "Attendance write proposed by the Odoo agent"
    _order = "id desc"

    user_id = fields.Many2one(
        "res.users",
        string="Owner",
        required=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.uid,
        help="Odoo user id from the delegation token (odoo_uid).",
    )
    attendance_id = fields.Many2one(
        "hr.attendance",
        required=True,
        index=True,
        ondelete="cascade",
    )
    action_type = fields.Selection(
        [
            ("attendance.reduce_regular", "Reduce regular hours"),
            ("attendance.captain_overtime", "Captain overtime decision"),
        ],
        required=True,
    )
    method = fields.Selection(
        [
            ("action_reduce_regular", "Set recognized hours"),
            ("action_captain_overtime", "Captain overtime decision"),
        ],
        required=True,
    )
    arguments_json = fields.Text(required=True)
    reason = fields.Text(required=True)
    summary_vi = fields.Text(
        string="Vietnamese summary",
        required=True,
        help="What the user sees before confirming.",
    )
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
    claim_key = fields.Char(readonly=True)
    execute_key = fields.Char(readonly=True)
    error_message = fields.Text(readonly=True)
    task_id = fields.Char(index=True)
    request_id = fields.Char(index=True)

    def get_arguments(self):
        self.ensure_one()
        return json.loads(self.arguments_json or "{}")
