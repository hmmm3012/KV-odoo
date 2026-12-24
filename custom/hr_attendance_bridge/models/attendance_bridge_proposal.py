# -*- coding: utf-8 -*-

import json
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError


EVIDENCE_CLEANUP_GRACE_MINUTES = 5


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
        index=True,
        ondelete="cascade",
        help="Target shift for session actions; empty for off-system close and daily allowance.",
    )
    action_type = fields.Selection(
        [
            ("attendance.set_recognized_hours", "Set recognized hours"),
            ("attendance.reduce_regular", "Set recognized hours"),
            ("attendance.captain_overtime", "Captain overtime decision"),
            ("attendance.hr_overtime", "HR overtime review"),
            ("attendance.deny", "Deny session"),
            ("attendance.undo_deny", "Undo deny session"),
            ("attendance.restore", "Restore session"),
            ("attendance.confirm_checkout", "Confirm checkout"),
            ("attendance.correct_boundary", "Correct boundary"),
            ("attendance.offsystem_close", "Create off-system close"),
            ("attendance.allowance_set", "Set daily allowance"),
            ("kpi.score_set", "Set daily KPI score"),
            ("kpi.lock", "Lock monthly KPI sheet"),
            ("contract.assign_number", "Assign contract number"),
            ("contract.remove", "Remove contract"),
        ],
        required=True,
    )
    method = fields.Selection(
        [
            ("action_set_recognized_hours", "Set recognized hours"),
            ("action_reduce_regular", "Set recognized hours"),
            ("action_captain_overtime", "Captain overtime decision"),
            ("action_hr_overtime", "HR overtime review"),
            ("action_deny_session", "Deny session"),
            ("action_undo_deny_session", "Undo deny session"),
            ("action_restore_session", "Restore session"),
            ("action_confirm_checkout", "Confirm checkout"),
            ("hr.attendance.correction.submit_for", "Submit time correction"),
            ("hr.attendance.offsystem.close.create", "Create off-system close"),
            ("hr.attendance.daily.allowance.set", "Set daily allowance"),
            ("action_save", "Save daily KPI score"),
            ("action_hr_lock", "Lock monthly KPI sheet"),
            ("action_kv_assign_contract_number", "Assign contract number"),
            ("action_kv_remove_contract", "Remove contract"),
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

    # The bridge saves proposals. The write permission in the ACL is for
    # evidence files: Odoo asks for it on the record they are attached to.
    @api.model_create_multi
    def create(self, vals_list):
        self._check_server_write()
        return super().create(vals_list)

    def write(self, vals):
        self._check_server_write()
        return super().write(vals)

    def _check_server_write(self):
        if not self.env.su:
            raise AccessError(self.env._("Proposals are saved by the attendance bridge only."))

    def get_arguments(self):
        self.ensure_one()
        return json.loads(self.arguments_json or "{}")

    def _evidence_attachments(self):
        self.ensure_one()
        return self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name),
            ("res_id", "=", self.id),
            ("res_field", "=", False),
        ])

    def _delete_evidence_attachments(self):
        for proposal in self:
            attachments = proposal._evidence_attachments()
            if attachments:
                attachments.sudo().unlink()

    @api.model
    def _cron_cleanup_evidence(self):
        now = fields.Datetime.now()
        cutoff = now - timedelta(minutes=EVIDENCE_CLEANUP_GRACE_MINUTES)
        proposals = self.sudo()
        stale = proposals.search([
            ("state", "in", ("pending", "processing")),
            ("expires_at", "<", now),
        ])
        if stale:
            stale.write({"state": "expired"})
        doomed = proposals.search([
            ("state", "in", ("expired", "dismissed")),
            ("expires_at", "<", cutoff),
        ])
        if doomed:
            doomed._delete_evidence_attachments()
        attachments = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name),
            ("res_field", "=", False),
            ("create_date", "<", cutoff),
        ])
        orphans = attachments.filtered(
            lambda attachment: not proposals.browse(attachment.res_id).exists()
        )
        if orphans:
            orphans.sudo().unlink()
