# -*- coding: utf-8 -*-

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import format_datetime

from odoo.addons.kv_locale.models.tools import format_user_date

EVIDENCE_ATTACHMENT_DESCRIPTION = "hr_attendance_offsystem.evidence"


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
    can_decide_session = fields.Boolean(
        related="attendance_id.can_decide_session",
    )
    can_undo_deny = fields.Boolean(
        related="attendance_id.can_undo_deny",
    )
    allow_foreign_employee = fields.Boolean(
        string="Cho phép nhân sự bãi khác",
        compute="_compute_allow_foreign_employee",
    )

    # Fields a person can change on the close form. After create, write() rejects them.
    # Stored computes (hours, shift label, work date) stay writable so the linked
    # shift can still be adjusted or denied.
    _LOCKED_AFTER_CREATE = frozenset({
        "employee_id",
        "department_id",
        "check_in",
        "check_out",
        "reason",
        "evidence_note",
        "attachment_ids",
    })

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

    @api.depends_context("uid", "su")
    def _compute_allow_foreign_employee(self):
        allowed = self.env["hr.attendance.offsystem.close"]._user_is_hr()
        for close in self:
            close.allow_foreign_employee = allowed

    @api.model
    def _department_domain(self):
        if self._user_is_hr():
            return []
        return [("id", "in", self.env.user._hr_site_captain_department_ids())]

    @api.model
    def _default_offsystem_department(self):
        """First parking lot the current user can open the hub for.

        HR/admin accounts may have zero, one, or many authorized departments;
        requiring exactly one left department_id empty and blocked opening the
        hub with a not-null error. Prefer a real parking lot when available.
        """
        domain = self._department_domain()
        departments = self.env["hr.department"].search(domain, order="id")
        if not departments:
            return self.env["hr.department"]
        lot = departments.filtered("attendance_location_id")[:1]
        return lot or departments[:1]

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

    def _attendance_conflict(self):
        """Existing shift a new close would overlap, as (code, error) or (False, None).

        Core hr.attendance validates overlaps at create, but its message is a
        raw ValidationError and an older open punch can be hidden behind a
        newer closed record. Check both cases here and explain what to fix.
        """
        self.ensure_one()
        check_in = self.check_in
        check_out = self.check_out
        if not check_in or not check_out or check_out <= check_in:
            return False, None
        employee = self.employee_id.sudo()
        employee_name = employee.name or str(employee.id)
        Attendance = self.env["hr.attendance"].sudo()
        open_attendance = Attendance.search([
            ("employee_id", "=", employee.id),
            ("check_out", "=", False),
            ("check_in", "<", check_out),
        ], order="check_in desc, id desc", limit=1)
        if open_attendance:
            return "open_shift", UserError(self.env._(
                "Employee %(employee)s has an open attendance since %(time)s. "
                "Confirm checkout or adjust that shift before creating an "
                "off-system close.",
                employee=employee_name,
                time=format_datetime(
                    self.env, open_attendance.check_in, dt_format="dd/MM/yyyy HH:mm",
                ),
            ))
        overlapping = Attendance.search([
            ("employee_id", "=", employee.id),
            ("check_in", "<", check_out),
            ("check_out", ">", check_in),
        ], order="check_in desc", limit=1)
        if overlapping:
            start = format_datetime(
                self.env, overlapping.check_in, dt_format="dd/MM/yyyy HH:mm",
            )
            end = format_datetime(
                self.env, overlapping.check_out, dt_format="dd/MM/yyyy HH:mm",
            )
            if overlapping.session_state == "denied":
                return "overlapping_denied_shift", UserError(self.env._(
                    "Employee %(employee)s already has a denied attendance from "
                    "%(start)s to %(end)s (0 hours). Open the timesheet for that "
                    "day, click the 0 cell to undo the denial or restore the "
                    "shift instead of creating an overlapping off-system close.",
                    employee=employee_name,
                    start=start,
                    end=end,
                ))
            zero_hours = (
                (overlapping.payroll_regular_hours or 0.0) <= 0.0
                and (overlapping.payroll_overtime_hours or 0.0) <= 0.0
            )
            if zero_hours:
                return "overlapping_zero_hour_shift", UserError(self.env._(
                    "Employee %(employee)s already has a 0-hour attendance from "
                    "%(start)s to %(end)s (too short or missing checkout). Open "
                    "the timesheet for that day and click the 0 cell to adjust "
                    "that shift instead of creating an overlapping off-system "
                    "close.",
                    employee=employee_name,
                    start=start,
                    end=end,
                ))
            return "overlapping_shift", UserError(self.env._(
                "Employee %(employee)s already has attendance from %(start)s to "
                "%(end)s. Adjust that shift instead of creating an overlapping "
                "off-system close.",
                employee=employee_name,
                start=start,
                end=end,
            ))
        return False, None

    def _creation_refusal(self):
        """Why this user may not create this close, as (code, error) or (False, None).

        create() raises the error. The attendance bridge asks before it offers
        the close to the user.
        """
        self.ensure_one()
        self._check_department_access()
        if not self._user_is_hr() and not self._employee_in_department(
            self.employee_id, self.department_id
        ):
            return "employee_not_in_yard", UserError(self.env._(
                "Nhân viên không thuộc bãi xe đã chọn."
            ))
        return self._attendance_conflict()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("department_id") and vals.get("employee_id"):
                employee = self.env["hr.employee"].browse(vals["employee_id"])
                vals["department_id"] = employee.sudo().department_id.id
        records = super().create(vals_list)
        for close in records:
            _code, error = close._creation_refusal()
            if error:
                raise error
            close._create_attendance()
            for attachment in close.attachment_ids:
                attachment.write({
                    "res_model": close._name,
                    "res_id": close.id,
                })
        return records

    def _linked_attendance(self):
        self.ensure_one()
        if not self.attendance_id:
            raise UserError(self.env._("Ca làm việc chưa được tạo."))
        return self.attendance_id

    def action_adjust_hours(self):
        """Open Điều chỉnh giờ công on the linked shift, not on this close."""
        self.ensure_one()
        return self._linked_attendance().action_open_correction_wizard()

    def action_deny_shift(self):
        """Deny the linked shift. The close record itself stays unchanged."""
        self.ensure_one()
        return self._linked_attendance().action_deny_session()

    def action_undo_deny_shift(self):
        """Open Undo Deny on the linked shift from the off-system hub."""
        self.ensure_one()
        return self._linked_attendance().action_open_undo_deny_wizard()

    def action_restore_shift(self):
        """Open Restore Session on the linked shift for HR."""
        self.ensure_one()
        return self._linked_attendance().action_open_restore_wizard()

    def write(self, vals):
        if self._LOCKED_AFTER_CREATE & set(vals):
            raise UserError(self.env._(
                "Bản ghi chốt công đã tạo không sửa được. "
                "Dùng Điều chỉnh giờ công hoặc Từ chối ca trên ca đã tạo."
            ))
        return super().write(vals)

    def unlink(self):
        # Deleting a close also deletes its shift, so an HR role alone is not enough.
        # Record rules on the shift still limit an officer to the employees they manage.
        user = self.env.user
        if not (
            self.env.su
            or user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("base.group_system")
        ):
            raise AccessError(self.env._(
                "Chỉ người có quyền Chấm công được xóa bản ghi chốt công ngoài."
            ))
        attachments = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name),
            ("res_id", "in", self.ids),
        ]) | self.sudo().mapped("attachment_ids")
        for close in self:
            attendance = close.attendance_id
            if attendance and attendance.session_state != "closed":
                attendance.sudo().unlink()
        result = super().unlink()
        # Odoo already deletes files attached to a deleted record; only the others are left.
        attachments.sudo().exists().unlink()
        return result

    def _evidence_display(self):
        self.ensure_one()
        parts = []
        if (self.evidence_note or "").strip():
            parts.append(self.evidence_note.strip())
        if self.attachment_ids:
            evidence = self.attachment_ids.filtered(
                lambda attachment: attachment.description == EVIDENCE_ATTACHMENT_DESCRIPTION
            )
            if evidence:
                names = ", ".join(sorted(evidence.mapped("name")))
                parts.append(
                    self.env._(
                        "%(count)d ảnh minh chứng: %(names)s",
                        count=len(evidence),
                        names=names,
                    )
                )
            manual = self.attachment_ids - evidence
            if manual or not evidence:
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