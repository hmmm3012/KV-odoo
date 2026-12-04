# -*- coding: utf-8 -*-

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from odoo.addons.kv_locale.models.tools import format_user_date
class HrAttendanceOffsystemClose(models.Model):
    _name = "hr.attendance.offsystem.close"
    _description = "Chốt công ngoài hệ thống"
    _order = "work_date desc, check_in desc, id desc"

    name = fields.Char(compute="_compute_name", store=True)
    employee_id = fields.Many2one(
        "hr.employee",
        string="Nhân viên",
        required=True,
        index=True,
        ondelete="restrict",
    )
    department_id = fields.Many2one(
        "hr.department",
        string="Bãi xe",
        required=True,
        index=True,
        ondelete="restrict",
    )
    company_id = fields.Many2one(
        related="department_id.company_id",
        store=True,
        index=True,
    )
    check_in = fields.Datetime(string="Giờ vào", required=True)
    check_out = fields.Datetime(string="Giờ ra", required=True)
    work_date = fields.Date(string="Ngày làm việc", compute="_compute_work_date", store=True, index=True)
    shift_label = fields.Char(string="Ca làm việc", compute="_compute_shift_label", store=True)
    reason = fields.Text(string="Lý do", required=True)
    evidence_note = fields.Text(string="Minh chứng (mô tả)")
    attachment_ids = fields.Many2many(
        "ir.attachment",
        "hr_attendance_offsystem_close_attachment_rel",
        "close_id",
        "attachment_id",
        string="Hình ảnh minh chứng",
    )
    attendance_id = fields.Many2one(
        "hr.attendance",
        string="Phiên chấm công",
        readonly=True,
        copy=False,
        ondelete="set null",
    )
    regular_hours = fields.Float(
        string="Giờ công thường",
        compute="_compute_hours",
        store=True,
        digits=(16, 2),
    )
    overtime_hours = fields.Float(
        string="Giờ tăng ca",
        compute="_compute_hours",
        store=True,
        digits=(16, 2),
    )
    created_by_id = fields.Many2one(
        "res.users",
        string="Người tạo",
        readonly=True,
        default=lambda self: self.env.uid,
    )
    created_at = fields.Datetime(
        string="Thời điểm tạo",
        readonly=True,
        default=fields.Datetime.now,
    )
    session_state = fields.Selection(
        related="attendance_id.session_state",
        string="Trạng thái ca",
        readonly=True,
    )

    _SHIFT_FIELDS = ("employee_id", "department_id", "check_in", "check_out")

    @api.depends("employee_id", "work_date")
    def _compute_name(self):
        for close in self:
            if close.employee_id and close.work_date:
                close.name = "%s — %s" % (
                    close.employee_id.name,
                    format_user_date(close.env, close.work_date),
                )
            else:
                close.name = False

    @api.depends("check_in")
    def _compute_work_date(self):
        tz = self.env.user.tz or "UTC"
        for close in self:
            if close.check_in:
                local = fields.Datetime.context_timestamp(close.with_context(tz=tz), close.check_in)
                close.work_date = local.date()
            else:
                close.work_date = False

    @api.depends("employee_id", "department_id")
    def _compute_shift_label(self):
        Timesheet = self.env["hr.attendance.timesheet.wizard"]
        for close in self:
            if not close.employee_id:
                close.shift_label = False
                continue
            kind = Timesheet._employee_work_shift_kind(close.employee_id.sudo())
            close.shift_label = "Ca Đêm" if kind == "night" else "Ca Ngày"

    @api.depends(
        "attendance_id",
        "attendance_id.payroll_regular_hours",
        "attendance_id.payroll_overtime_hours",
        "attendance_id.overtime_state",
        "attendance_id.captain_approved_hours",
    )
    def _compute_hours(self):
        Timesheet = self.env["hr.attendance.timesheet.wizard"]
        for close in self:
            attendance = close.attendance_id
            if not attendance:
                close.regular_hours = 0.0
                close.overtime_hours = 0.0
                continue
            regular, overtime = Timesheet._timesheet_hours(attendance)
            close.regular_hours = regular
            close.overtime_hours = overtime

    @api.model
    def _user_is_hr(self):
        user = self.env.user
        return (
            self.env.su
            or user.has_group("hr.group_hr_user")
            or user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("base.group_system")
        )

    @api.model
    def _department_domain(self):
        if self._user_is_hr():
            return []
        return [("id", "in", self.env.user._hr_site_captain_department_ids())]

    @api.model
    def _employee_domain(self):
        if self._user_is_hr():
            return []
        department_ids = self.env.user._hr_site_captain_department_ids()
        if not department_ids:
            return [("id", "=", 0)]
        return [("department_id", "child_of", department_ids)]

    def _check_department_access(self):
        self.ensure_one()
        self._check_department_access_for_department(self.department_id)

    @api.model
    def _check_department_access_for_department(self, department):
        department.sudo().with_user(self.env.user).check_access("read")

    def _employee_in_department(self, employee, department):
        """Check site membership without reading hr.version fields as captain.

        Odoo 19 stores department_id on hr.version; captains lack hr.group_hr_user.
        """
        if not employee or not department:
            return False
        dept_ids = department.sudo().search([("id", "child_of", department.id)]).ids
        return employee.sudo().department_id.id in dept_ids

    @api.constrains("check_in", "check_out")
    def _check_bounds(self):
        now = fields.Datetime.now()
        for close in self:
            if not close.check_in or not close.check_out:
                continue
            if close.check_out <= close.check_in:
                raise ValidationError(self.env._("Giờ ra phải sau giờ vào."))
            if close.check_in > now or close.check_out > now:
                raise ValidationError(self.env._("Không được chọn thời gian trong tương lai."))

    @api.constrains("reason")
    def _check_reason(self):
        for close in self:
            if not (close.reason or "").strip():
                raise ValidationError(self.env._("Lý do chốt công là bắt buộc."))

    def _prepare_attendance_vals(self):
        self.ensure_one()
        location = self.department_id.attendance_location_id
        return {
            "employee_id": self.employee_id.id,
            "check_in": self.check_in,
            "check_out": self.check_out,
            "in_mode": "offsystem_close",
            "out_mode": "offsystem_close",
            "in_department_id": self.department_id.id,
            "out_department_id": self.department_id.id,
            "in_location_id": location.id if location else False,
            "out_location_id": location.id if location else False,
        }

    def _create_attendance(self):
        self.ensure_one()
        if self.attendance_id:
            return self.attendance_id
        Attendance = self.env["hr.attendance"].sudo()
        attendance = Attendance.create(self._prepare_attendance_vals())
        attendance.offsystem_close_id = self.id
        self.attendance_id = attendance.id
        return attendance

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("department_id") and vals.get("employee_id"):
                employee = self.env["hr.employee"].browse(vals["employee_id"])
                vals["department_id"] = employee.sudo().department_id.id
        records = super().create(vals_list)
        for close in records:
            close._check_department_access()
            if not close._employee_in_department(close.employee_id, close.department_id):
                raise UserError(self.env._(
                    "Nhân viên không thuộc bãi xe đã chọn."
                ))
            close._create_attendance()
            for attachment in close.attachment_ids:
                attachment.write({
                    "res_model": close._name,
                    "res_id": close.id,
                })
        return records

    def action_open_close(self):
        """Open this close in an editable dialog.

        The hub list is a readonly computed many2many. Odoo then opens the
        row in readonly mode, so Save is not available after create.
        """
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Chốt công ngoài"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
        }

    def write(self, vals):
        shift_changed = bool(set(self._SHIFT_FIELDS) & set(vals))
        if shift_changed:
            for close in self:
                department = close.department_id
                if vals.get("department_id"):
                    department = self.env["hr.department"].browse(vals["department_id"])
                self._check_department_access_for_department(department)
        res = super().write(vals)
        if shift_changed:
            for close in self:
                if not close._employee_in_department(close.employee_id, close.department_id):
                    raise UserError(self.env._(
                        "Nhân viên không thuộc bãi xe đã chọn."
                    ))
                if close.attendance_id:
                    # Portal rejects later edits of the original punch unless
                    # this context is set. Without it, saving the close fails.
                    close.attendance_id.sudo().with_context(
                        attendance_original_punch=True,
                    ).write(close._prepare_attendance_vals())
        if "attachment_ids" in vals:
            for close in self:
                for attachment in close.attachment_ids:
                    if attachment.res_model != close._name or attachment.res_id != close.id:
                        attachment.write({
                            "res_model": close._name,
                            "res_id": close.id,
                        })
        return res

    def unlink(self):
        if not self._user_is_hr():
            raise AccessError(self.env._("Chỉ nhân sự được xóa bản ghi chốt công ngoài."))
        for close in self:
            attendance = close.attendance_id
            if attendance and attendance.session_state != "closed":
                attendance.sudo().unlink()
        return super().unlink()

    def _evidence_display(self):
        self.ensure_one()
        parts = []
        if (self.evidence_note or "").strip():
            parts.append(self.evidence_note.strip())
        if self.attachment_ids:
            parts.append(self.env._("Có file đính kèm"))
        return "\n".join(parts)

    @api.model
    def _month_bounds(self, month_date):
        start = month_date.replace(day=1)
        end = start + relativedelta(months=1, days=-1)
        return start, end

    @api.model
    def _search_for_hub(self, department, month_date):
        start, end = self._month_bounds(month_date)
        return self.search([
            ("department_id", "child_of", department.id),
            ("work_date", ">=", start),
            ("work_date", "<=", end),
        ], order="work_date, employee_id, check_in")