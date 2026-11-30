# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import UserError


class HrAttendanceValidatingTransferWizard(models.TransientModel):
    _name = "hr.attendance.validating.transfer.wizard"
    _description = "Transfer Validating Lot Ownership"

    attendance_id = fields.Many2one(
        "hr.attendance",
        string="Shift",
        required=True,
        readonly=True,
    )
    employee_id = fields.Many2one(related="attendance_id.employee_id", readonly=True)
    in_department_id = fields.Many2one(related="attendance_id.in_department_id", readonly=True)
    out_department_id = fields.Many2one(related="attendance_id.out_department_id", readonly=True)
    department_id = fields.Many2one(
        "hr.department",
        string="New Validating Lot",
        required=True,
        domain="[('id', 'in', candidate_department_ids)]",
    )
    candidate_department_ids = fields.Many2many(
        "hr.department",
        compute="_compute_candidate_department_ids",
    )
    reason = fields.Text(string="Reason", required=True)

    @api.depends("attendance_id", "attendance_id.in_department_id", "attendance_id.out_department_id")
    def _compute_candidate_department_ids(self):
        for wizard in self:
            attendance = wizard.attendance_id
            departments = (
                attendance._resolve_punch_department("in")
                | attendance._resolve_punch_department("out")
            )
            wizard.candidate_department_ids = departments

    def action_apply(self):
        self.ensure_one()
        attendance = self.attendance_id
        if self.department_id not in self.candidate_department_ids:
            raise UserError(self.env._(
                "The new validating lot must be the check-in or check-out lot."
            ))
        attendance.action_hr_transfer_validating_department(self.department_id, self.reason)
        return {"type": "ir.actions.act_window_close"}