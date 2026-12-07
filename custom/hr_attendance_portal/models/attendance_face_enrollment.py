# -*- coding: utf-8 -*-

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError


class HrAttendanceFaceEnrollment(models.Model):
    _name = "hr.attendance.face.enrollment"
    _description = "Attendance Face Enrollment"
    _order = "changed_at desc, id desc"
    _rec_name = "employee_name"

    employee_id = fields.Many2one(
        "hr.employee",
        string="Employee",
        index=True,
        ondelete="set null",
        readonly=True,
    )
    employee_name = fields.Char(string="Employee Name", readonly=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        index=True,
        readonly=True,
    )
    user_id = fields.Many2one(
        "res.users",
        string="Changed By",
        readonly=True,
        index=True,
    )
    changed_at = fields.Datetime(
        string="Changed At",
        required=True,
        readonly=True,
        index=True,
    )
    source = fields.Selection(
        [
            ("already_enrolled", "Already Enrolled"),
            ("face_image", "Face Photo"),
            ("register_button", "Register Face"),
            ("hr_photo", "HR Photo"),
            ("department_change", "Department Change"),
            ("clear", "Cleared"),
        ],
        string="Source",
        required=True,
        readonly=True,
        index=True,
    )
    image = fields.Binary(
        string="Face Photo",
        attachment=True,
        readonly=True,
    )
    embedding = fields.Binary(
        string="Face Embedding",
        attachment=False,
        readonly=True,
        groups="base.group_system",
    )
    previous_enrollment_id = fields.Many2one(
        "hr.attendance.face.enrollment",
        string="Previous Enrollment",
        readonly=True,
        index=True,
        ondelete="restrict",
    )
    note = fields.Text(string="Note", readonly=True)

    def _maintenance_allowed(self):
        return (
            self.env.uid == SUPERUSER_ID
            and self.env.context.get("attendance_face_history_maintenance")
        )

    def write(self, vals):
        if not self._maintenance_allowed():
            raise UserError(self.env._("Face enrollment history cannot be changed."))
        return super().write(vals)

    def unlink(self):
        if not self._maintenance_allowed():
            raise UserError(self.env._("Face enrollment history cannot be deleted."))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        """Append-only. Callers copy the photo and embedding before the live fields change."""
        return super().create(vals_list)
