# -*- coding: utf-8 -*-

import base64
from io import BytesIO

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import file_path

from odoo.addons.kv_locale.models.tools import format_user_date

try:
    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell
except ImportError:
    load_workbook = None
    MergedCell = ()


class HrAttendanceOffsystemHub(models.TransientModel):
    _name = "hr.attendance.offsystem.hub"
    _description = "Chốt công ngoài"

    department_id = fields.Many2one(
        "hr.department",
        string="Bãi xe",
        required=True,
        domain=lambda self: self.env["hr.attendance.offsystem.close"]._department_domain(),
    )
    month_date = fields.Date(
        string="Tháng",
        required=True,
        help="Ngày đầu tháng.",
    )
    close_ids = fields.Many2many(
        "hr.attendance.offsystem.close",
        string="Danh sách chốt công",
        compute="_compute_close_ids",
    )
    close_count = fields.Integer(compute="_compute_close_ids")
    export_file = fields.Binary(attachment=False)
    export_file_name = fields.Char()

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        values.setdefault("month_date", today.replace(day=1))
        if "department_id" in fields_list and not values.get("department_id"):
            department_ids = self.env.user._hr_site_captain_department_ids()
            departments = self.env["hr.department"].browse(department_ids).exists()
            if len(departments) == 1:
                values["department_id"] = departments.id
        return values

    @api.depends("department_id", "month_date")
    def _compute_close_ids(self):
        Close = self.env["hr.attendance.offsystem.close"]
        for hub in self:
            if hub.department_id and hub.month_date:
                hub.close_ids = Close._search_for_hub(hub.department_id, hub.month_date)
            else:
                hub.close_ids = Close.browse()
            hub.close_count = len(hub.close_ids)

    @api.model
    def action_open_offsystem_hub(self):
        hub = self.create({})
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Chốt công ngoài"),
            "res_model": self._name,
            "res_id": hub.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_reload(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }

    def _month_bounds(self):
        self.ensure_one()
        start = self.month_date.replace(day=1)
        end = start + relativedelta(months=1, days=-1)
        return start, end

    def action_create_close(self):
        self.ensure_one()
        if not self.department_id:
            raise UserError(self.env._("Chọn bãi xe trước."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Tạo chốt công ngoài"),
            "res_model": "hr.attendance.offsystem.close",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_department_id": self.department_id.id,
            },
        }

    def action_export_bm02(self):
        self.ensure_one()
        if not load_workbook:
            raise UserError(self.env._("Không xuất được Excel trên máy chủ này (thiếu openpyxl)."))
        if not self.department_id or not self.month_date:
            raise UserError(self.env._("Chọn bãi xe và tháng trước."))
        self.env["hr.attendance.offsystem.close"]._check_department_access_for_department(
            self.department_id,
        )
        closes = self.close_ids.sorted(
            key=lambda c: (
                c.work_date or fields.Date.today(),
                (c.employee_id.emp_code or "") if "emp_code" in c.employee_id._fields else "",
                c.check_in or fields.Datetime.now(),
            )
        )
        content = self._render_bm02(closes)
        start, end = self._month_bounds()
        filename = "BM02_Chot_cong_ngoai_%s_%s.xlsx" % (
            (self.department_id.name or "Bai").replace(" ", "_"),
            start.strftime("%m%Y"),
        )
        self.write({
            "export_file": base64.b64encode(content),
            "export_file_name": filename,
        })
        return {
            "type": "ir.actions.act_url",
            "url": (
                "/web/content?model=%s&id=%s&field=export_file"
                "&filename_field=export_file_name&download=true"
            ) % (self._name, self.id),
            "target": "download",
        }

    def _render_bm02(self, closes):
        try:
            template_path = file_path(
                "hr_attendance_offsystem/static/BM02-chot-cong-ngoai-template.xlsx",
            )
        except FileNotFoundError:
            raise UserError(self.env._("Không tìm thấy mẫu BM02."))
        workbook = load_workbook(template_path)
        sheet = workbook["BM02"]
        company = self.department_id.company_id or self.env.company
        start, end = self._month_bounds()
        sheet.cell(row=1, column=1).value = company.name or ""
        sheet.cell(row=7, column=3).value = self.department_id.display_name or ""
        sheet.cell(row=7, column=7).value = self.env._(
            "Từ ngày %(start)s đến ngày %(end)s",
            start=format_user_date(self.env, start),
            end=format_user_date(self.env, end),
        )
        row = 10
        tz = self.env.user.tz or "UTC"
        for index, close in enumerate(closes, start=1):
            # Captain export: read the roster fields with sudo after the
            # department scope check above. Odoo 19 routes job_id through
            # hr.employee.version_id, which captains cannot read directly.
            employee = close.employee_id.sudo()
            job = employee.job_id.name if employee.job_id else ""
            work_date = format_user_date(self.env, close.work_date) if close.work_date else ""
            check_in = close.check_in
            check_out = close.check_out
            if check_in:
                check_in = fields.Datetime.context_timestamp(
                    close.with_context(tz=tz), check_in
                ).replace(tzinfo=None)
            if check_out:
                check_out = fields.Datetime.context_timestamp(
                    close.with_context(tz=tz), check_out
                ).replace(tzinfo=None)
            sheet.cell(row=row, column=1).value = index
            if "emp_code" in employee._fields:
                sheet.cell(row=row, column=2).value = employee.emp_code or ""
            sheet.cell(row=row, column=3).value = employee.name or ""
            sheet.cell(row=row, column=4).value = job
            sheet.cell(row=row, column=5).value = work_date
            sheet.cell(row=row, column=6).value = close.shift_label or ""
            sheet.cell(row=row, column=7).value = check_in
            sheet.cell(row=row, column=8).value = check_out
            sheet.cell(row=row, column=9).value = close.regular_hours or 0.0
            sheet.cell(row=row, column=10).value = close.overtime_hours or 0.0
            sheet.cell(row=row, column=11).value = close.reason or ""
            sheet.cell(row=row, column=12).value = close._evidence_display()
            row += 1
        for clear_row in range(row, 42):
            for col in range(1, 13):
                cell = sheet.cell(row=clear_row, column=col)
                # BM02 has merged title/signature cells; openpyxl exposes the
                # non-anchor cells as read-only MergedCell instances.
                if isinstance(cell, MergedCell):
                    continue
                cell.value = None
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()
