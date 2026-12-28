# -*- coding: utf-8 -*-

import json
import re
import unicodedata
from calendar import monthrange
from collections import defaultdict
from datetime import timedelta
from io import BytesIO

from markupsafe import Markup
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from odoo.tools import float_compare, float_is_zero, float_round, html_escape
from odoo.tools.misc import format_datetime

from odoo.addons.kv_locale.models.tools import format_user_date
import xlsxwriter  # Odoo 19: no longer re-exported by odoo.tools.misc

WEEKDAYS = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")
MAX_EXPORT_DAYS = 62
PROP_WORK_SHIFT = "Ca làm việc"
MOBILE_TAG_CANONICAL = "CĐCĐ"
MOBILE_TAG_ASCII = "CDCD"


class HrAttendanceTimesheetWizard(models.TransientModel):
    _name = "hr.attendance.timesheet.wizard"
    _description = "Attendance Timesheet"

    department_id = fields.Many2one(
        "hr.department",
        string="Parking Lot",
        required=True,
        domain=lambda self: self._department_domain(),
    )
    department_ids = fields.Many2many(
        "hr.department",
        "hr_attendance_timesheet_multi_dept_rel",
        "wizard_id",
        "department_id",
        string="Xuất nhiều bãi xe",
        domain=lambda self: self._department_domain(),
        help="Chỉ nhân sự/người phụ trách chấm công dùng được. Chọn nhiều bãi để xuất chung một file Excel, mỗi bãi một trang. Bỏ trống để xuất bãi đang xem.",
    )
    can_export_multi_lot = fields.Boolean(compute="_compute_can_export_multi_lot")
    date_from = fields.Date(string="Date From", required=True)
    date_to = fields.Date(string="Date To", required=True)
    allowance_month = fields.Date(
        string="Tháng",
        help="Tháng dùng cho tab Phụ cấp (lưu ngày đầu tháng).",
    )
    preview_html = fields.Html(
        string="Timesheet Preview",
        sanitize=False,
        readonly=True,
    )
    allowance_date = fields.Date(string="Ngày")
    allowance_grid_html = fields.Html(
        string="Phụ cấp trong ngày",
        sanitize=False,
    )
    allowance_summary_html = fields.Html(
        string="Phụ cấp",
        sanitize=False,
    )

    @api.model
    def _user_is_hr_timesheet(self):
        user = self.env.user
        return bool(
            self.env.su
            or user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("base.group_system")
        )

    @api.depends_context("uid", "su")
    def _compute_can_export_multi_lot(self):
        allowed = self._user_is_hr_timesheet()
        for wizard in self:
            wizard.can_export_multi_lot = allowed

    @api.model
    def _department_domain(self):
        if self._user_is_hr_timesheet():
            return []
        return [("id", "in", self.env.user._hr_site_captain_department_ids())]

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        values.setdefault("date_from", today.replace(day=1))
        values.setdefault("date_to", today)
        if "allowance_month" in fields_list and not values.get("allowance_month"):
            values["allowance_month"] = today.replace(day=1)
        elif values.get("allowance_month"):
            values["allowance_month"] = self._normalize_allowance_month(
                values["allowance_month"]
            )
        period_from, period_to = self._allowance_bounds_from_values(values)
        if "allowance_date" in fields_list:
            values["allowance_date"] = self._coerce_allowance_date(
                period_from, period_to, values.get("allowance_date")
            )
        if "department_id" in fields_list and not values.get("department_id"):
            department_ids = self.env.user._hr_site_captain_department_ids()
            departments = self.env["hr.department"].browse(department_ids).exists()
            roots = departments.filtered(lambda dept: not dept.parent_id or dept.parent_id not in departments)
            if len(roots) == 1:
                values["department_id"] = roots.id
        if values.get("department_id") and values.get("date_from") and values.get("date_to"):
            wizard = self.new(values)
            try:
                values["preview_html"] = wizard._render_preview_html()
            except (AccessError, UserError):
                values["preview_html"] = False
        if values.get("department_id") and period_from and period_to:
            wizard = self.new(values)
            values["allowance_grid_html"] = wizard._safe_allowance_html(
                wizard._render_allowance_grid_html
            )
            values["allowance_summary_html"] = wizard._safe_allowance_html(
                wizard._render_allowance_summary_html
            )
        return values

    @api.model
    def _normalize_allowance_month(self, value):
        month = fields.Date.to_date(value) if value else False
        if not month:
            return False
        return month.replace(day=1)

    @api.model
    def _allowance_bounds_from_values(self, values):
        month = self._normalize_allowance_month(values.get("allowance_month"))
        if not month:
            return False, False
        last_day = monthrange(month.year, month.month)[1]
        return month, month.replace(day=last_day)

    def _allowance_period(self):
        """Calendar month bounds for the Phụ cấp tab."""
        self.ensure_one()
        month = self._normalize_allowance_month(self.allowance_month)
        if not month:
            raise UserError(self.env._("Chọn tháng phụ cấp."))
        last_day = monthrange(month.year, month.month)[1]
        return month, month.replace(day=last_day)

    @api.model
    def _coerce_allowance_date(self, date_from, date_to, current=None):
        """Keep the edited day inside the timesheet filter, preferring today."""
        today = fields.Date.context_today(self)
        current = fields.Date.to_date(current) if current else False
        date_from = fields.Date.to_date(date_from) if date_from else False
        date_to = fields.Date.to_date(date_to) if date_to else False
        if not date_from or not date_to or date_from > date_to:
            return current or today
        if current and date_from <= current <= date_to:
            return current
        if date_from <= today <= date_to:
            return today
        return date_to

    @api.onchange("department_id", "allowance_month")
    def _onchange_allowance_period(self):
        if self.allowance_month:
            self.allowance_month = self._normalize_allowance_month(self.allowance_month)
        period_from, period_to = False, False
        try:
            period_from, period_to = self._allowance_period()
        except UserError:
            pass
        self.allowance_date = self._coerce_allowance_date(
            period_from, period_to, self.allowance_date
        )
        self._assign_allowance_html()

    @api.onchange("department_id", "date_from", "date_to")
    def _onchange_timesheet_filters(self):
        self.preview_html = False
        if not (self.department_id and self.date_from and self.date_to):
            return
        if self.date_from > self.date_to:
            return
        if (self.date_to - self.date_from).days + 1 > MAX_EXPORT_DAYS:
            return
        try:
            self.preview_html = self._render_preview_html()
        except (AccessError, UserError):
            self.preview_html = False

    @api.onchange("allowance_date")
    def _onchange_allowance_date(self):
        if not self.department_id:
            self.allowance_grid_html = False
            return
        self.allowance_grid_html = self._safe_allowance_html(self._render_allowance_grid_html)

    def action_preview(self):
        self.ensure_one()
        period_from, period_to = self._allowance_period()
        self.allowance_date = self._coerce_allowance_date(
            period_from, period_to, self.allowance_date
        )
        self.preview_html = self._render_preview_html()
        self._assign_allowance_html()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
            "context": dict(self.env.context),
        }

    def action_export(self):
        self.ensure_one()
        self._check_export()
        self._export_departments()
        return {
            "type": "ir.actions.act_url",
            "url": "/hr_attendance_portal/timesheet/%s" % self.id,
            "target": "download",
        }

    def action_reset_row_order(self):
        """Clear saved row order for this lot and rebuild the preview A→Z."""
        self.ensure_one()
        self._check_export()
        self._reset_row_order(self.department_id)
        self.preview_html = self._render_preview_html()
        return True

    def _check_department_access_for(self, department):
        department = department.sudo()
        if not department:
            raise UserError(self.env._("Choose the parking lot to export."))
        user = self.env.user
        if self._user_is_hr_timesheet():
            return department
        if user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            if department.id not in user._hr_site_captain_department_ids():
                raise AccessError(self.env._("You cannot open this parking lot timesheet."))
            return department
        raise AccessError(self.env._("You cannot open this parking lot timesheet."))

    def _check_department_access(self):
        """Ensure the current user may build a timesheet for this parking lot."""
        self.ensure_one()
        return self._check_department_access_for(self.sudo().department_id)

    def _export_departments(self):
        """Parking lots to include in the export workbook.

        The single-lot wizard keeps exporting ``department_id``. HR/officers may
        also select many lots; each one becomes its own worksheet in the same
        file instead of producing several files.
        """
        self.ensure_one()
        selected = self.sudo().department_ids
        if not selected:
            self._check_department_access()
            return self.sudo().department_id
        if not self._user_is_hr_timesheet():
            raise AccessError(self.env._(
                "Only HR can export multiple parking lots in one file."
            ))
        for department in selected:
            self._check_department_access_for(department)
        return selected.sorted(lambda department: ((department.name or "").casefold(), department.id))

    def _check_export(self):
        self.ensure_one()
        if not self.date_from or not self.date_to:
            raise UserError(self.env._("Choose the dates to export."))
        if self.date_from > self.date_to:
            raise UserError(self.env._("The start date must be on or before the end date."))
        if (self.date_to - self.date_from).days + 1 > MAX_EXPORT_DAYS:
            raise UserError(self.env._("Export at most %s days at a time.", MAX_EXPORT_DAYS))
        self._check_department_access()

    def _check_allowance(self):
        self.ensure_one()
        self._allowance_period()
        self._check_department_access()

    @api.model
    def _check_row_order_department(self, department):
        department = department.sudo()
        if not department:
            raise UserError(self.env._("Choose the parking lot to export."))
        department.with_user(self.env.user).check_access("read")
        return department

    @api.model
    def save_row_order(self, department_id, employee_ids):
        """Persist display order for one section of a parking-lot timesheet.

        ``employee_ids`` is the section's employee list in the new top-to-bottom
        order. Other sections keep their existing ranks.
        """
        department = self._check_row_order_department(
            self.env["hr.department"].browse(int(department_id))
        )
        employee_ids = [int(employee_id) for employee_id in (employee_ids or []) if employee_id]
        if not employee_ids:
            return True
        employees = self.env["hr.employee"].browse(employee_ids).exists()
        if set(employees.ids) != set(employee_ids):
            raise UserError(self.env._("Some employees in the timesheet order no longer exist."))
        Order = self.env["hr.attendance.timesheet.row.order"]
        existing = {
            order.employee_id.id: order
            for order in Order.search([
                ("department_id", "=", department.id),
                ("employee_id", "in", employee_ids),
            ])
        }
        for index, employee_id in enumerate(employee_ids):
            sequence = (index + 1) * 10
            order = existing.get(employee_id)
            if order:
                if order.sequence != sequence:
                    order.sequence = sequence
            else:
                Order.create({
                    "department_id": department.id,
                    "employee_id": employee_id,
                    "sequence": sequence,
                })
        return True

    @api.model
    def _reset_row_order(self, department):
        department = self._check_row_order_department(department)
        self.env["hr.attendance.timesheet.row.order"].search([
            ("department_id", "=", department.id),
        ]).unlink()
        return True

    def _timesheet_row_order_map(self):
        self.ensure_one()
        orders = self.env["hr.attendance.timesheet.row.order"].search([
            ("department_id", "=", self.department_id.id),
        ])
        return {order.employee_id.id: order.sequence for order in orders}

    @api.model
    def _sort_employees_for_timesheet(self, employees, order_map):
        return employees.sorted(
            lambda employee: (
                order_map.get(employee.id, 10**9),
                (employee.name or "").casefold(),
                employee.id,
            )
        )

    def _filename(self):
        self.ensure_one()
        start, end = self.date_from, self.date_to
        if (
            start.year == end.year
            and start.month == end.month
            and start.day == 1
            and (end + timedelta(days=1)).month != end.month
        ):
            period = "T%s.%s" % (start.month, start.year)
        else:
            period = "%s-%s" % (start.strftime("%d%m%Y"), end.strftime("%d%m%Y"))
        departments = self._export_departments()
        if len(departments) > 1:
            return "BCC %s - Nhieu bai.xlsx" % period
        department = departments[:1] or self.department_id
        label = re.sub(r"\s+", " ", re.sub(r"[^\w .\-()]+", " ", department.name or "")).strip()
        return "BCC %s%s.xlsx" % (period, (" " + label) if label else "")

    def _prepare_timesheet_for_department(self, department):
        """Build the payload for one lot without changing this wizard's lot."""
        self.ensure_one()
        if (
            not self.sudo().department_ids
            and department.id == self.department_id.id
        ):
            return self._prepare_timesheet()
        wizard = self.new({
            "department_id": department.id,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "allowance_month": self.allowance_month,
        })
        return wizard._prepare_timesheet()

    @api.model
    def _xlsx_sheet_name(self, department, used=None):
        base = re.sub(r"[:\\/?*\[\]]", " ", department.name or "Bảng công").strip() or "Bảng công"
        candidate = base[:31]
        if used is None:
            return candidate
        index = 2
        while candidate.casefold() in used:
            suffix = " (%d)" % index
            candidate = (base[:31 - len(suffix)] + suffix).strip()
            index += 1
        used.add(candidate.casefold())
        return candidate

    def _timesheet_departments(self):
        """Departments that belong to the selected parking lot.

        A timesheet is always for one lot. Parent groups such as "Bãi xe" that
        contain several parking lots are rejected so support staff who worked
        one day at one lot do not inherit hours from every sibling lot.
        """
        self.ensure_one()
        self._check_department_access()
        department = self.sudo().department_id
        Depart = self.sudo().env["hr.department"]
        child_lots = Depart.search([
            ("id", "child_of", department.id),
            ("id", "!=", department.id),
            ("attendance_location_id", "!=", False),
        ])
        if child_lots:
            raise UserError(self.env._(
                "Select a specific parking lot. Combined timesheets for %(name)s "
                "are not allowed because they mix hours from %(lots)s."
            ) % {
                "name": department.display_name,
                "lots": ", ".join(child_lots.mapped("name")[:8])
                + ("…" if len(child_lots) > 8 else ""),
            })
        return Depart.search([("id", "child_of", department.id)])

    def _prepare_timesheet(self):
        """Build official, mobile, and support rows for the selected parking lot.

        Official staff belong to the lot's department and are not tagged CĐCĐ.
        Mobile (Cơ động) staff belong to the lot and carry the CĐCĐ tag.
        Support staff belong somewhere else and checked in at this lot.
        Day/night sections follow the employee Property "Ca làm việc"
        (missing value defaults to day). A day cell only sums hours from
        shifts that actually happened at this lot (regular + approved
        overtime). Daily allowances remain on the Phụ cấp day grid; the
        timesheet's single Phụ cấp column edits monthly allowances.
        """
        self.ensure_one()
        self._check_export()
        dates = []
        cursor = self.date_from
        while cursor <= self.date_to:
            dates.append(cursor)
            cursor += timedelta(days=1)

        department = self.department_id
        monthly_month = self._monthly_allowance_month()
        monthly_types = {}
        if monthly_month:
            Monthly = self.env["hr.attendance.monthly.allowance"].sudo()
            for record in Monthly.search([
                ("department_id", "=", department.id),
                ("month", "=", monthly_month),
            ]):
                monthly_types[record.employee_id.id] = record.allowance_type
        allowance_labels = dict(
            self.env["hr.attendance.daily.allowance"]._fields["allowance_type"].selection
        )
        departments = self._timesheet_departments()
        department_ids = set(departments.ids)
        location_ids = set(departments.mapped("attendance_location_id").ids)
        buckets = {}
        # Day cells sum payroll hours, but every turn on that day (including
        # denied and 0-hour shifts) stays linked so a captain can open it and
        # fix the hidden blocker instead of hitting an off-system conflict.
        attendances = self._timesheet_attendances(department_ids, location_ids).sorted(
            key=lambda attendance: (attendance.check_in, attendance.id)
        )
        for attendance in attendances:
            work_date = self._timesheet_date(attendance)
            if not work_date or work_date < self.date_from or work_date > self.date_to:
                continue
            employee = attendance.employee_id
            slot = buckets.setdefault(employee.id, {}).setdefault(work_date, {})
            slot.setdefault("attendance_ids", []).append(attendance.id)
            regular, overtime = self._timesheet_hours(attendance)
            if float_is_zero(regular, precision_digits=2) and float_is_zero(overtime, precision_digits=2):
                continue
            slot["regular"] = float_round((slot.get("regular") or 0.0) + regular, precision_digits=2)
            slot["overtime"] = float_round((slot.get("overtime") or 0.0) + overtime, precision_digits=2)

        order_map = self._timesheet_row_order_map()
        Employees = self.sudo().env["hr.employee"]
        # Archived employees disappear from the active roster. Keep them on
        # historical sheets when they have attendance or a monthly allowance
        # in this period, instead of dropping them or moving them to support.
        department_employees = Employees.with_context(active_test=False).search(
            [("department_id", "in", list(department_ids))],
            order="name, id",
        )
        roster_candidates = department_employees.filtered(
            lambda employee: (
                employee.active
                or employee.id in buckets
                or employee.id in monthly_types
            )
        )
        official_employees = self._sort_employees_for_timesheet(
            roster_candidates,
            order_map,
        )
        official_ids = set(official_employees.ids)
        support_employees = self._sort_employees_for_timesheet(
            Employees.browse([
                employee_id for employee_id in buckets if employee_id not in official_ids
            ]),
            order_map,
        )

        def has_hours(employee):
            return any(
                (slot.get("regular") or 0.0) or (slot.get("overtime") or 0.0)
                for slot in buckets.get(employee.id, {}).values()
            )

        def rows_for(employees, kind, support=False, require_hours=False):
            people = []
            for employee in employees:
                if self._employee_work_shift_kind(employee) != kind:
                    continue
                if require_hours and not has_hours(employee):
                    continue
                row = self._timesheet_row(
                    employee,
                    dates,
                    buckets.get(employee.id, {}),
                    kind,
                    support=support,
                )
                allowance_type = monthly_types.get(employee.id) or False
                row["monthly_allowance"] = allowance_type
                row["monthly_allowance_label"] = (
                    allowance_labels.get(allowance_type, allowance_type)
                    if allowance_type
                    else ""
                )
                people.append(row)
            return people

        mobile_employees = official_employees.filtered(self._employee_is_mobile)
        roster_employees = official_employees - mobile_employees
        return {
            "department": department,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "dates": dates,
            "monthly_allowance_month": monthly_month,
            "monthly_allowance_types": [
                {"value": key, "label": allowance_labels.get(key, key)}
                for key in self.env["hr.attendance.daily.allowance"]._allowed_type_keys(
                    department
                )
            ],
            "official_day": rows_for(roster_employees, "day"),
            "official_night": rows_for(roster_employees, "night"),
            "mobile_day": rows_for(mobile_employees, "day"),
            "mobile_night": rows_for(mobile_employees, "night"),
            "support_day": rows_for(support_employees, "day", support=True, require_hours=True),
            "support_night": rows_for(support_employees, "night", support=True, require_hours=True),
        }

    def _timesheet_attendances(self, department_ids, location_ids):
        cache_key = (
            self.date_from,
            self.date_to,
            frozenset(department_ids),
            frozenset(location_ids),
        )
        # Recordsets reject unknown attributes, so keep the cache on the cursor.
        cache_store = getattr(self.env.cr, "_kv_timesheet_attendance_cache", None)
        if cache_store is None:
            cache_store = {}
            setattr(self.env.cr, "_kv_timesheet_attendance_cache", cache_store)
        record_key = (self._ids, cache_key)
        cached = cache_store.get(record_key)
        if cached is not None:
            return cached
        self._check_department_access()
        start = fields.Datetime.to_datetime(self.date_from) - timedelta(days=1)
        end = fields.Datetime.to_datetime(self.date_to) + timedelta(days=2)
        domain = [
            ("check_in", ">=", start),
            ("check_in", "<", end),
        ]
        # Pull punches owned by this lot (validating or in/out marks), plus
        # unmarked punches of staff who belong here (legacy rows without site
        # marks). Do not pull every punch of lot staff — other lots' marked
        # shifts must stay out.
        alternatives = [
            ("validating_department_id", "in", list(department_ids)),
            ("in_department_id", "in", list(department_ids)),
            ("out_department_id", "in", list(department_ids)),
        ]
        if location_ids:
            alternatives += [
                ("in_location_id", "in", list(location_ids)),
                ("out_location_id", "in", list(location_ids)),
            ]
        unmarked_home = [
            "&", "&", "&", "&",
            ("employee_id.department_id", "in", list(department_ids)),
            ("in_department_id", "=", False),
            ("out_department_id", "=", False),
            ("in_location_id", "=", False),
            ("out_location_id", "=", False),
        ]
        # Staff flagged to count on both sheets: their punches belong on the
        # home department even when validating points at the punch lot.
        home_and_punch = [
            "&",
            ("employee_id.department_id", "in", list(department_ids)),
            ("employee_id.department_id.timesheet_home_and_punch", "=", True),
        ]
        # One "|" per extra clause after the first. alternatives are leaves;
        # unmarked_home and home_and_punch are each one AND-group operand.
        site = ["|"] * (len(alternatives) + 1) + alternatives + unmarked_home + home_and_punch
        attendances = self.sudo().env["hr.attendance"].search(domain + site)
        attendances = attendances.filtered(
            lambda attendance: self._matches_site(attendance, department_ids, location_ids)
        )
        cache_store[record_key] = attendances
        return attendances

    @api.model
    def _matches_site(self, attendance, department_ids, location_ids):
        """A shift belongs to the lot that owns payroll for that session.

        When HR has set (or the system computed) ``validating_department_id``,
        timesheet hours follow that validating department — including after HR
        transfers validating authority on a cross-site shift. A personnel
        department with ``timesheet_by_employee_department`` is that validating
        department for its employees, so a punch at another lot does not add
        hours to that lot.

        ``timesheet_home_and_punch`` keeps the punch on that validating lot and
        also on the employee's department. Matching either place is enough.
        The attendance is still one row, so a punch whose home department is
        the punch lot is not added twice on that sheet.

        Without a validating department (legacy rows), check-in department wins
        over location so a punch marked for lot A is never counted on lot B just
        because GPS resolved a shared/nearby location. Check-out marks are only
        used when check-in has no site. Fully unmarked punches still fall back
        to the employee's home lot.
        """
        home = attendance.employee_id.department_id
        if (
            home
            and home.timesheet_home_and_punch
            and not home.timesheet_by_employee_department
            and home.id in department_ids
        ):
            return True

        validating = attendance.validating_department_id.id
        if validating:
            return validating in department_ids

        in_department = attendance.in_department_id.id
        out_department = attendance.out_department_id.id
        in_location = attendance.in_location_id.id
        out_location = attendance.out_location_id.id

        if in_department:
            return in_department in department_ids
        if in_location:
            return in_location in location_ids
        if out_department:
            return out_department in department_ids
        if out_location:
            return out_location in location_ids

        employee_department = attendance.employee_id.department_id
        return bool(employee_department) and employee_department.id in department_ids

    @api.model
    def _timesheet_date(self, attendance):
        start, _end = attendance._session_bounds()
        if not start:
            return False
        return fields.Datetime.context_timestamp(attendance, start).date()

    @api.model
    def _fold_ascii(self, value):
        # Đ/đ do not decompose under NFKD; map them before stripping marks.
        text = (value or "").replace("Đ", "D").replace("đ", "d")
        text = unicodedata.normalize("NFKD", text)
        return "".join(char for char in text if not unicodedata.combining(char)).casefold()

    @api.model
    def _is_mobile_tag_name(self, name):
        folded = re.sub(r"[\s_-]+", "", self._fold_ascii(name))
        return folded == MOBILE_TAG_ASCII.casefold()

    @api.model
    def _mobile_category_ids(self):
        categories = self.env["hr.employee.category"].search([])
        return categories.filtered(lambda category: self._is_mobile_tag_name(category.name)).ids

    @api.model
    def _employee_is_mobile(self, employee):
        # Captains export timesheets without hr.group_hr_user; tags stay readable via sudo.
        return any(
            self._is_mobile_tag_name(category.name)
            for category in employee.sudo().category_ids
        )

    @api.model
    def _employee_work_shift_kind(self, employee):
        """Return 'day' or 'night'; an unset "Ca làm việc" counts as day."""
        return self._employee_work_shift_value(employee) or "day"

    @api.model
    def _employee_work_shift_value(self, employee):
        """Return 'day', 'night', or False from the employee Property "Ca làm việc".

        Captains may lack hr.group_hr_user, so Properties are read with sudo.
        """
        visible = employee.sudo()
        company = visible.company_id
        definitions = company.employee_properties_definition or []
        definition = next(
            (item for item in definitions if item.get("string") == PROP_WORK_SHIFT),
            None,
        )
        if not definition:
            return False
        raw = (visible.employee_properties or {}).get(definition.get("name"))
        if not raw:
            return False
        if definition.get("type") == "selection":
            options = {
                option[0]: option[1]
                for option in (definition.get("selection") or [])
                if option
            }
            label = options.get(raw) or raw
        else:
            label = raw
        folded = re.sub(r"\s+", " ", self._fold_ascii(str(label))).strip()
        if folded in ("ca dem", "night", "ca night"):
            return "night"
        return "day"

    @api.model
    def _merge_mobile_employee_tags(self):
        """Collapse CDCD / cđcd / CĐCĐ variants into one canonical CĐCĐ tag."""
        Category = self.env["hr.employee.category"].sudo()
        duplicates = Category.search([]).filtered(
            lambda category: self._is_mobile_tag_name(category.name)
        )
        if not duplicates:
            return Category.browse()
        canonical = duplicates.filtered(lambda category: category.name == MOBILE_TAG_CANONICAL)[:1]
        if not canonical:
            canonical = duplicates.sorted("id")[:1]
            conflict = Category.search([
                ("name", "=", MOBILE_TAG_CANONICAL),
                ("id", "not in", duplicates.ids),
            ], limit=1)
            if conflict:
                canonical = conflict
                duplicates |= conflict
            elif canonical.name != MOBILE_TAG_CANONICAL:
                canonical.name = MOBILE_TAG_CANONICAL
        extras = duplicates - canonical
        if extras:
            employees = self.env["hr.employee"].sudo().search([
                ("category_ids", "in", extras.ids),
            ])
            for employee in employees:
                employee.category_ids = (employee.category_ids - extras) | canonical
            extras.unlink()
        return canonical

    @api.model
    def _timesheet_hours(self, attendance):
        """Regular hours are the recognized payroll hours.

        Overtime is the payroll figure after the captain has reviewed, or the
        captain's approved hours while a legacy HR review is still open.
        """
        regular = attendance.payroll_regular_hours or 0.0
        state = attendance.overtime_state
        if state in ("captain_reviewed", "closed", "hr_discrepancy"):
            overtime = attendance.payroll_overtime_hours or 0.0
        elif state == "pending_hr_review":
            overtime = attendance.captain_approved_hours or 0.0
        else:
            overtime = 0.0
        return (
            float_round(regular, precision_digits=2),
            float_round(overtime, precision_digits=2),
        )

    @api.model
    def _timesheet_row(self, employee, dates, by_date, kind, support=False):
        days = []
        day_turns = []
        regular = 0.0
        overtime = 0.0
        worked_days = 0
        for day in dates:
            slot = by_date.get(day) or {}
            day_regular = slot.get("regular") or 0.0
            day_overtime = slot.get("overtime") or 0.0
            total = float_round(day_regular + day_overtime, precision_digits=2)
            regular = float_round(regular + day_regular, precision_digits=2)
            overtime = float_round(overtime + day_overtime, precision_digits=2)
            if not float_is_zero(total, precision_digits=2):
                worked_days += 1
            days.append(total)
            day_turns.append(tuple(slot.get("attendance_ids") or ()))
        visible = employee.sudo()
        job = visible.job_id.name or ""
        support_site = (visible.department_id.name or "") if support else ""
        return {
            "employee": employee,
            "name": employee.name or "",
            "code": (employee.emp_code or "") if "emp_code" in employee._fields else "",
            "job": job,
            "support_site": support_site,
            "shift": "Ca Đêm" if kind == "night" else "Ca Ngày",
            "days": days,
            "day_turns": day_turns,
            "total": float_round(regular + overtime, precision_digits=2),
            "regular": regular,
            "overtime": overtime,
            "worked_days": worked_days,
        }

    def _hour_cell_attendances(self, employee, work_date):
        """Turns that belong in one employee/day cell, same rules as the grid."""
        self.ensure_one()
        departments = self._timesheet_departments()
        department_ids = set(departments.ids)
        location_ids = set(departments.mapped("attendance_location_id").ids)
        matched = []
        for attendance in self._timesheet_attendances(department_ids, location_ids):
            if attendance.employee_id.id != employee.id:
                continue
            if self._timesheet_date(attendance) != work_date:
                continue
            matched.append(attendance)
        matched.sort(key=lambda attendance: (attendance.check_in, attendance.id))
        return matched

    def _selection_label(self, record, field_name):
        field = record._fields[field_name]
        value = record[field_name]
        if not value:
            return ""
        return dict(field._description_selection(self.env)).get(value, value)

    def _format_cell_datetime(self, value):
        if not value:
            return ""
        return format_datetime(self.env, value, dt_format="dd/MM/yyyy HH:mm")

    def _hour_cell_actions(self, attendance):
        """Same buttons as the attendance form. Flags stay on the record."""
        user = self.env.user
        is_hr = user.has_group("hr_attendance.group_hr_attendance_officer")
        is_captain = user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
        actions = []

        def add(method, label, kind, confirm=None, rejected=False):
            if not hasattr(type(attendance), method):
                return
            item = {"method": method, "label": label, "kind": kind}
            if confirm:
                item["confirm"] = confirm
            if rejected:
                item["rejected"] = True
            actions.append(item)

        if attendance.can_review_overtime:
            add("action_open_overtime_wizard", "Duyệt làm thêm", "wizard")
            add(
                "action_open_overtime_wizard",
                "Từ chối làm thêm",
                "wizard",
                rejected=True,
            )
        if attendance.can_decide_session:
            add("action_open_correction_wizard", "Điều chỉnh giờ công", "wizard")
        if attendance.can_decide_session and attendance.session_state != "denied":
            add("action_deny_session", "Từ chối ca", "confirm", confirm="Từ chối ca này?")
        if attendance.can_undo_deny and (is_hr or is_captain):
            add("action_open_undo_deny_wizard", "Hoàn tác từ chối", "wizard")
        if attendance.can_hr_review:
            add("action_open_hr_overtime_wizard", "Nhân sự đối chiếu làm thêm", "wizard")
        if is_hr and attendance.is_cross_site:
            add("action_open_transfer_validating_wizard", "Chuyển quyền bãi chủ", "wizard")
        if is_hr and attendance.session_state == "denied":
            add("action_open_restore_wizard", "Khôi phục ca", "wizard")
        if is_hr and attendance.session_state != "closed":
            add("action_close_session", "Chốt ca", "call")
        if is_hr and attendance.session_state == "closed":
            add("action_reopen_session", "Bỏ chốt", "confirm", confirm="Bỏ chốt ca này?")
        return actions

    def _hour_cell_turn(self, attendance):
        """Readable summary. ``attendance`` is the caller's own record, not sudo."""
        regular, overtime = self._timesheet_hours(attendance)
        total = float_round(regular + overtime, precision_digits=2)
        return {
            "id": attendance.id,
            "check_in": self._format_cell_datetime(attendance.check_in),
            "check_out": self._format_cell_datetime(attendance.check_out),
            "effective_check_in": self._format_cell_datetime(attendance.effective_check_in),
            "effective_check_out": self._format_cell_datetime(attendance.effective_check_out),
            "regular_hours": self._format_hours(regular),
            "overtime_hours": self._format_hours(overtime),
            "candidate_hours": self._format_hours(attendance.overtime_candidate_hours or 0.0),
            "cell_hours": self._format_hours(total),
            "session_state": attendance.session_state or "",
            "session_label": self._selection_label(attendance, "session_state"),
            "overtime_state": attendance.overtime_state or "",
            "overtime_label": self._selection_label(attendance, "overtime_state"),
            "actions": self._hour_cell_actions(attendance),
        }

    def get_hour_cell(self, employee_id, work_date):
        """Turns behind one timesheet hour cell, for the captain panel.

        The client sends the employee and the day. This recomputes the link
        with the same site and date rules as the grid, then drops any turn
        the user cannot read. It does not approve, reject, or edit hours.
        """
        self.ensure_one()
        self._check_export()
        work_date = fields.Date.to_date(work_date)
        if not work_date or work_date < self.date_from or work_date > self.date_to:
            raise UserError(self.env._("That day is outside this timesheet."))
        employee = self.env["hr.employee"].browse(int(employee_id)).exists()
        if not employee:
            raise UserError(self.env._("That employee is not on this timesheet."))
        departments = self._timesheet_departments()
        on_roster = employee.sudo().department_id.id in set(departments.ids)
        matched = self._hour_cell_attendances(employee, work_date)
        if not on_roster and not matched:
            raise UserError(self.env._("That employee is not on this timesheet."))
        turns = []
        for attendance in matched:
            visible = self.env["hr.attendance"].browse(attendance.id).exists()
            if not visible or not visible.has_access("read"):
                continue
            turns.append(self._hour_cell_turn(visible))
        if turns:
            name = self.env["hr.attendance"].browse(turns[0]["id"]).employee_id.name or ""
        elif on_roster:
            name = employee.sudo().name or ""
        else:
            raise UserError(self.env._("That employee is not on this timesheet."))
        return {
            "employee_id": employee.id,
            "employee_name": name,
            "work_date": fields.Date.to_string(work_date),
            "work_date_label": format_user_date(self.env, work_date),
            "turns": turns,
        }

    def hour_cell_form_action(self, attendance_id):
        """Open one grid turn on the captain attendance form.

        Same form as ``action_site_captain_attendance`` (staging action 898):
        ``view_hr_attendance_form_captain``, including the portal buttons
        composed onto that primary view. ``views`` is set so the client can
        open it from ``call_kw`` without ``clean_action``.
        """
        self.ensure_one()
        self._check_export()
        attendance = self.env["hr.attendance"].browse(int(attendance_id)).exists()
        if not attendance or not attendance.has_access("read"):
            raise UserError(self.env._("That employee is not on this timesheet."))
        departments = self._timesheet_departments()
        department_ids = set(departments.ids)
        location_ids = set(departments.mapped("attendance_location_id").ids)
        linked = self._timesheet_attendances(department_ids, location_ids)
        if attendance not in linked:
            raise UserError(self.env._("That employee is not on this timesheet."))
        view = self.env.ref("hr_attendance_portal.view_hr_attendance_form_captain")
        return {
            "type": "ir.actions.act_window",
            "name": attendance.employee_id.name or "",
            "res_model": "hr.attendance",
            "res_id": attendance.id,
            "view_mode": "form",
            "views": [[view.id, "form"]],
            "target": "new",
            "context": {
                "create": False,
                "edit": False,
                "delete": False,
                "kv_timesheet_shift": True,
            },
        }

    @api.model
    def _allowance_given_name(self, full_name):
        """Short display label for matrix cells (drop leading family name when possible)."""
        parts = (full_name or "").strip().split()
        if len(parts) >= 2:
            return " ".join(parts[-2:])
        return full_name or ""

    @api.model
    def _format_hours(self, value):
        if float_is_zero(value, precision_digits=2):
            return ""
        return ("%0.2f" % value).rstrip("0").rstrip(".")

    @api.model
    def _is_half_hour(self, value):
        """True when displayed hours end in .5 (e.g. 11.5, 12.5)."""
        if float_is_zero(value, precision_digits=2):
            return False
        rounded = float_round(value, precision_digits=2)
        fraction = abs(rounded) % 1.0
        return float_compare(fraction, 0.5, precision_digits=2) == 0

    @api.model
    def _day_cell_css(self, value):
        text = self._format_hours(value)
        css = "kv-day kv-num"
        if not text:
            css += " kv-blank"
        elif self._is_half_hour(value):
            css += " kv-half"
        return css, text

    def _render_day_cell(self, value, work_date=None, attendance_ids=None):
        """Hour cell. Totals omit the date and stay inert."""
        css, text = self._day_cell_css(value)
        if not work_date:
            return '<td class="%s">%s</td>' % (css, html_escape(text))
        ids = [int(attendance_id) for attendance_id in (attendance_ids or [])]
        date_attr = work_date.isoformat()
        if ids:
            css += " kv-day-turn"
            cell_title = "Xem ca"
            if not text:
                # A denied or under-25-minute turn still exists. Show a 0
                # marker instead of the invisible kv-blank cell so the blocker
                # is discoverable from the timesheet.
                css = css.replace(" kv-blank", "") + " kv-day-zero"
                text = "0"
                cell_title = "Có ca 0 giờ — bấm để xem"
            return (
                '<td class="%s" data-work-date="%s" data-attendance-ids="%s" '
                'role="button" tabindex="0" title="%s">%s</td>'
                % (
                    css,
                    html_escape(date_attr),
                    html_escape(",".join(str(attendance_id) for attendance_id in ids)),
                    html_escape(cell_title),
                    html_escape(text),
                )
            )
        css += " kv-day-empty"
        return (
            '<td class="%s" data-work-date="%s" title="Không có ca">%s</td>'
            % (css, html_escape(date_attr), html_escape(text))
        )

    def _render_monthly_allowance_cell(self, person, month, allowed_types):
        """Single Phụ cấp column cell: monthly allowance dropdown per employee."""
        current = person.get("monthly_allowance") or ""
        css = "kv-summary kv-allowance-cell"
        if not month:
            return (
                '<td class="%s kv-muted" '
                'title="Chọn khoảng ngày trong một tháng để ghi phụ cấp tháng">—</td>'
                % css
            )
        options = [
            {"value": item["value"], "label": item["label"]}
            for item in (allowed_types or [])
        ]
        values = {item["value"] for item in options}
        if current and current not in values:
            options.append({
                "value": current,
                "label": person.get("monthly_allowance_label") or current,
            })
        parts = [
            '<select class="form-select form-select-sm kv-timesheet-monthly-allowance" '
            'aria-label="Phụ cấp tháng của %s" data-employee-id="%s" data-month="%s" '
            'data-current="%s">'
            % (
                html_escape(person.get("name") or ""),
                int(person["employee"].id),
                html_escape(fields.Date.to_string(month)),
                html_escape(current),
            ),
            '<option value="">—</option>',
        ]
        for item in options:
            selected = ' selected="selected"' if item["value"] == current else ""
            parts.append(
                '<option value="%s"%s>%s</option>'
                % (
                    html_escape(item["value"]),
                    selected,
                    html_escape(item["label"]),
                )
            )
        parts.append("</select>")
        if current:
            css += " has-allowance"
        return '<td class="%s">%s</td>' % (css, "".join(parts))

    @api.model
    def _timesheet_site_totals(self, payload):
        """Sum regular/overtime/total hours for the whole parking lot."""
        people = (
            list(payload.get("official_day") or [])
            + list(payload.get("official_night") or [])
            + list(payload.get("mobile_day") or [])
            + list(payload.get("mobile_night") or [])
            + list(payload.get("support_day") or [])
            + list(payload.get("support_night") or [])
        )
        day_count = len(payload.get("dates") or [])
        days = [0.0] * day_count
        regular = 0.0
        overtime = 0.0
        total = 0.0
        worked_days = 0
        for person in people:
            person_days = person.get("days") or []
            for index in range(day_count):
                value = person_days[index] if index < len(person_days) else 0.0
                days[index] = float_round(days[index] + value, precision_digits=2)
            regular = float_round(regular + (person.get("regular") or 0.0), precision_digits=2)
            overtime = float_round(overtime + (person.get("overtime") or 0.0), precision_digits=2)
            total = float_round(total + (person.get("total") or 0.0), precision_digits=2)
            worked_days += person.get("worked_days") or 0
        return {
            "days": days,
            "regular": regular,
            "overtime": overtime,
            "total": total,
            "worked_days": worked_days,
            "people_count": len([person for person in people if not float_is_zero(person.get("total") or 0.0, precision_digits=2)]),
        }

    def _ensure_allowance_department(self, department):
        """Captains may record allowances only on lots they already run."""
        department = self._check_row_order_department(department)
        user = self.env.user
        if user.has_group("hr_attendance.group_hr_attendance_officer") or user.has_group("base.group_system"):
            return department
        if department.id not in set(user._hr_site_captain_department_ids()):
            raise AccessError(self.env._("Bạn không được ghi phụ cấp cho bãi này."))
        return department

    def _safe_allowance_html(self, renderer):
        try:
            return renderer()
        except (AccessError, UserError) as error:
            message = error.args[0] if error.args else ""
            return Markup(
                '<div class="alert alert-warning mb-0">%s</div>' % html_escape(message)
            )

    def _assign_allowance_html(self):
        self.allowance_grid_html = self._safe_allowance_html(self._render_allowance_grid_html)
        self.allowance_summary_html = self._safe_allowance_html(self._render_allowance_summary_html)

    def _employees_with_hours_on(self, work_date):
        """Employees with payroll hours at this lot on ``work_date``."""
        self.ensure_one()
        departments = self._timesheet_departments()
        department_ids = set(departments.ids)
        location_ids = set(departments.mapped("attendance_location_id").ids)
        employees = self.env["hr.employee"]
        for attendance in self._timesheet_attendances(department_ids, location_ids):
            regular, overtime = self._timesheet_hours(attendance)
            if float_is_zero(regular, precision_digits=2) and float_is_zero(overtime, precision_digits=2):
                continue
            if self._timesheet_date(attendance) != work_date:
                continue
            employees |= attendance.employee_id
        return employees

    def _allowance_model(self):
        return self.env["hr.attendance.daily.allowance"]

    def _allowance_default_model(self):
        return self.env["hr.attendance.daily.allowance.default"]

    def _monthly_allowance_model(self):
        return self.env["hr.attendance.monthly.allowance"]

    def _monthly_allowance_month(self):
        """Calendar month for the single Phụ cấp column, or False when cross-month."""
        self.ensure_one()
        if not self.date_from or not self.date_to:
            return False
        if (self.date_from.year, self.date_from.month) != (
            self.date_to.year,
            self.date_to.month,
        ):
            return False
        return self.date_from.replace(day=1)

    @api.model
    def _allowance_site_department_ids(self, department):
        probe = self.new({"department_id": department.id})
        return set(probe._timesheet_departments().ids)

    @api.model
    def _allowance_eligible_employees(self, department):
        """Roster at the lot plus anyone who has punched at this workplace."""
        department = department.sudo()
        dept_ids = list(self._allowance_site_department_ids(department))
        if not dept_ids:
            return self.env["hr.employee"]
        departments = self.env["hr.department"].browse(dept_ids)
        location_ids = departments.mapped("attendance_location_id").ids
        roster_domain = [("department_id", "in", dept_ids)]
        site_domains = [
            [
                "|",
                ("attendance_ids.in_department_id", "in", dept_ids),
                ("attendance_ids.out_department_id", "in", dept_ids),
            ],
        ]
        if location_ids:
            site_domains.append([
                "|",
                ("attendance_ids.in_location_id", "in", location_ids),
                ("attendance_ids.out_location_id", "in", location_ids),
            ])
        domain = expression.OR([roster_domain, *site_domains])
        return self.env["hr.employee"].sudo().search(domain)

    @api.model
    def allowance_employees_without_hours(self, department_id, work_date, employee_ids):
        """Employee ids (subset of ``employee_ids``) with no payroll hours on ``work_date``."""
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        work_date = fields.Date.to_date(work_date)
        if not work_date:
            return []
        ids = sorted({int(employee_id) for employee_id in (employee_ids or []) if employee_id})
        if not ids:
            return []
        probe = self.new({
            "department_id": department.id,
            "date_from": work_date,
            "date_to": work_date,
            "allowance_date": work_date,
        })
        worked = set(probe._employees_with_hours_on(work_date).ids)
        return [employee_id for employee_id in ids if employee_id not in worked]

    @api.model
    def search_allowance_employees(self, department_id, term="", limit=15):
        """Autocomplete for the day grid: employees at the selected lot."""
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        term = (term or "").strip()
        limit = min(max(int(limit or 15), 1), 30)
        employees = self._allowance_eligible_employees(department)
        if term:
            folded_term = self._fold_ascii(term).lower()
            matched = self.env["hr.employee"]
            for employee in employees:
                name = self._fold_ascii(employee.name or "").lower()
                code = ""
                if "emp_code" in employee._fields:
                    code = self._fold_ascii(employee.emp_code or "").lower()
                if folded_term in name or (code and folded_term in code):
                    matched |= employee
            employees = matched
        employees = employees.sorted(
            lambda employee: ((employee.name or "").casefold(), employee.id)
        )[:limit]
        return [
            {
                "id": employee.id,
                "name": employee.sudo().name or "",
                "emp_code": (employee.emp_code or "") if "emp_code" in employee._fields else "",
            }
            for employee in employees
        ]

    @api.model
    def get_allowance_default_config(self, department_id):
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        Allowance = self._allowance_model()
        Default = self._allowance_default_model()
        allowed = Allowance._allowed_type_keys(department)
        labels = dict(Allowance._fields["allowance_type"].selection)
        rows_by_type = defaultdict(list)
        for row in Default.search(
            [("department_id", "=", department.id)],
            order="allowance_type, employee_id",
        ):
            rows_by_type[row.allowance_type].append(row)
        lines = []
        for key in allowed:
            people = []
            for row in rows_by_type.get(key, []):
                people.append({
                    "employee_id": row.employee_id.id,
                    "employee_name": row.employee_id.sudo().name or "",
                })
            if not people:
                people.append({"employee_id": False, "employee_name": ""})
            lines.append({
                "allowance_type": key,
                "label": labels.get(key, key),
                "employees": people,
            })
        return lines

    @api.model
    def save_allowance_defaults(self, department_id, lines):
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        if not isinstance(lines, list):
            raise UserError(self.env._("Danh sách mặc định không hợp lệ."))
        Allowance = self._allowance_model()
        Default = self._allowance_default_model().sudo()
        allowed = set(Allowance._allowed_type_keys(department))
        eligible = set(self._allowance_eligible_employees(department).ids)
        existing_rows = Default.search([("department_id", "=", department.id)])
        existing_by_type = defaultdict(list)
        for row in existing_rows:
            existing_by_type[row.allowance_type].append(row)
        wanted_by_type = defaultdict(list)
        for line in lines:
            if not isinstance(line, dict):
                raise UserError(self.env._("Danh sách mặc định không hợp lệ."))
            allowance_type = line.get("allowance_type")
            if allowance_type not in allowed:
                continue
            employee_id = int(line.get("employee_id") or 0)
            if not employee_id:
                continue
            if employee_id not in eligible:
                raise UserError(self.env._("Chọn nhân viên thuộc bãi này."))
            Allowance._check_type_for_department(allowance_type, department)
            if employee_id not in wanted_by_type[allowance_type]:
                wanted_by_type[allowance_type].append(employee_id)
        for allowance_type in allowed:
            wanted_ids = wanted_by_type.get(allowance_type, [])
            current_rows = existing_by_type.get(allowance_type, [])
            current_by_employee = {row.employee_id.id: row for row in current_rows}
            wanted_set = set(wanted_ids)
            for employee_id in wanted_ids:
                if employee_id not in current_by_employee:
                    Default.create({
                        "department_id": department.id,
                        "allowance_type": allowance_type,
                        "employee_id": employee_id,
                    })
            for row in current_rows:
                if row.employee_id.id not in wanted_set:
                    row.unlink()
        return True

    @api.model
    def apply_daily_allowance_defaults(
        self, department_id, work_date, date_from=False, date_to=False, only_empty=True
    ):
        """Preview site defaults on the day grid without persisting to the database."""
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        work_date = fields.Date.to_date(work_date)
        if not work_date:
            raise UserError(self.env._("Chọn ngày cần ghi phụ cấp."))
        period_from = fields.Date.to_date(date_from) if date_from else work_date
        period_to = fields.Date.to_date(date_to) if date_to else work_date
        probe = self.new({
            "department_id": department.id,
            "date_from": period_from,
            "date_to": period_to,
            "allowance_month": period_from.replace(day=1),
            "allowance_date": work_date,
        })
        return str(
            probe._render_allowance_grid_html(
                merge_defaults=True, only_empty=bool(only_empty)
            )
        )

    def _allowance_select_html(self, name, allowed, current_type, Allowance):
        parts = [
            '<select class="form-select form-select-sm" aria-label="%s">'
            % html_escape(name),
            '<option value="">—</option>',
        ]
        option_keys = list(allowed)
        if current_type and current_type not in option_keys:
            option_keys.append(current_type)
        labels = dict(Allowance._fields["allowance_type"].selection)
        for key in option_keys:
            selected = ' selected="selected"' if key == current_type else ""
            label = labels.get(key, key)
            parts.append(
                '<option value="%s"%s>%s</option>'
                % (html_escape(key), selected, html_escape(label))
            )
        parts.append("</select>")
        return "".join(parts)

    def _allowance_row_html(
        self, employee, current_type, stale, allowed, Allowance, persisted=False
    ):
        name = employee.sudo().name or ""
        persisted_attr = ' data-persisted="1"' if persisted else ""
        parts = [
            '<tr class="kv-allowance-row" data-employee-id="%s"%s>'
            % (int(employee.id), persisted_attr),
            '<td class="kv-allowance-name">%s' % html_escape(name),
        ]
        if stale:
            parts.append(' <span class="kv-allowance-stale">không có ca làm việc</span>')
        parts.append("</td><td>")
        parts.append(self._allowance_select_html(name, allowed, current_type, Allowance))
        parts.append(
            '</td><td class="kv-allowance-row-actions">'
            '<button type="button" class="btn btn-link btn-sm kv-allowance-row-remove" '
            'aria-label="Xóa nhân viên khỏi danh sách">Xóa</button>'
            "</td></tr>"
        )
        return "".join(parts)

    def _merge_default_allowance_types(self, department, day, by_employee, only_empty=True, worked=None):
        """Return per-employee allowance types from site defaults (in-memory only)."""
        merged = {
            employee_id: record.allowance_type
            for employee_id, record in by_employee.items()
        }
        Default = self._allowance_default_model().sudo()
        Allowance = self._allowance_model()
        eligible = set(self._allowance_eligible_employees(department).ids)
        worked_ids = set(worked.ids if worked is not None else self._employees_with_hours_on(day).ids)
        for row in Default.search([("department_id", "=", department.id)]):
            employee_id = row.employee_id.id
            if employee_id not in eligible and employee_id not in worked_ids:
                continue
            Allowance._check_type_for_department(row.allowance_type, department)
            current = merged.get(employee_id)
            if only_empty and current:
                continue
            merged[employee_id] = row.allowance_type
        return merged

    def _render_allowance_grid_html(self, merge_defaults=False, only_empty=True):
        self.ensure_one()
        self._ensure_allowance_department(self.department_id)
        self._check_allowance()
        period_from, period_to = self._allowance_period()
        day = self.allowance_date
        if not day or day < period_from or day > period_to:
            return Markup(
                '<div class="alert alert-info mb-0">Chọn một ngày trong tháng đang lọc.</div>'
            )
        Allowance = self._allowance_model()
        worked = self._employees_with_hours_on(day)
        existing = Allowance.search([
            ("department_id", "=", self.department_id.id),
            ("date", "=", day),
        ])
        by_employee = {record.employee_id.id: record for record in existing}
        display_types = {
            employee_id: record.allowance_type
            for employee_id, record in by_employee.items()
        }
        if merge_defaults:
            display_types = self._merge_default_allowance_types(
                self.department_id, day, by_employee, only_empty=only_empty,
                worked=worked,
            )
        employee_ids = set(display_types) if merge_defaults else set(by_employee)
        employees = self.env["hr.employee"].browse(employee_ids).sorted(
            lambda employee: ((employee.sudo().name or "").casefold(), employee.id)
        )
        allowed = Allowance._allowed_type_keys(self.department_id)
        labels = dict(Allowance._fields["allowance_type"].selection)
        option_payload = html_escape(json.dumps([
            {"value": key, "label": labels.get(key, key)} for key in allowed
        ]))
        parts = [
            '<div class="kv-allowance-grid" data-department-id="%s" data-date="%s" '
            'data-date-from="%s" data-date-to="%s" data-allowance-options="%s">'
            % (
                int(self.department_id.id),
                html_escape(fields.Date.to_string(day)),
                html_escape(fields.Date.to_string(period_from)),
                html_escape(fields.Date.to_string(period_to)),
                option_payload,
            ),
            '<div class="kv-allowance-toolbar">',
            '<div class="kv-allowance-search-wrap">',
            '<input type="search" class="form-control form-control-sm kv-allowance-search" '
            'placeholder="Tìm nhân viên tại bãi…" autocomplete="off" aria-label="Tìm nhân viên"/>',
            '<div class="kv-allowance-suggest" hidden></div>',
            '</div>',
            '<button type="button" class="btn btn-secondary btn-sm kv-allowance-apply-defaults">'
            "Áp dụng mặc định</button>",
            '<button type="button" class="btn btn-primary btn-sm kv-allowance-save">Lưu</button>',
            '<button type="button" class="btn btn-link btn-sm kv-allowance-edit-defaults">'
            "Cài mặc định bãi</button>",
            '<span class="kv-allowance-status" aria-live="polite"></span>',
            "</div>",
        ]
        parts.append('<table class="kv-allowance-table"><tbody>')
        if not employees:
            parts.append(
                '<tr class="kv-allowance-empty-row"><td colspan="3">'
                "Chưa có nhân viên. Dùng ô tìm kiếm phía trên để thêm."
                "</td></tr>"
            )
        else:
            for employee in employees:
                current_type = display_types.get(employee.id, "")
                stale = employee not in worked
                parts.append(
                    self._allowance_row_html(
                        employee,
                        current_type,
                        stale,
                        allowed,
                        Allowance,
                        persisted=employee.id in by_employee,
                    )
                )
        parts.extend(["</tbody></table>", "</div>"])
        return Markup("".join(parts))

    def _render_allowance_summary_html(self):
        self.ensure_one()
        self._ensure_allowance_department(self.department_id)
        self._check_allowance()
        period_from, period_to = self._allowance_period()
        Allowance = self._allowance_model()
        records = Allowance.search([
            ("department_id", "=", self.department_id.id),
            ("date", ">=", period_from),
            ("date", "<=", period_to),
        ], order="date, employee_id")
        allowed = list(Allowance._allowed_type_keys(self.department_id))
        labels = dict(Allowance._fields["allowance_type"].selection)
        extra_types = sorted({
            record.allowance_type
            for record in records
            if record.allowance_type not in allowed
        })
        type_keys = allowed + extra_types

        dates = []
        day = period_from
        while day <= period_to:
            dates.append(day)
            day += timedelta(days=1)

        matrix = defaultdict(lambda: defaultdict(list))
        rollup = defaultdict(lambda: defaultdict(int))
        rollup_names = {}
        for record in records:
            short = self._allowance_given_name(record.employee_id.sudo().name or "")
            matrix[record.allowance_type][record.date].append(short)
            employee_id = record.employee_id.id
            rollup[employee_id][record.allowance_type] += 1
            rollup_names[employee_id] = record.employee_id.sudo().name or ""

        parts = [
            '<div class="kv-allowance-summary" data-department-id="%s" data-date-from="%s" data-date-to="%s">'
            % (
                int(self.department_id.id),
                html_escape(fields.Date.to_string(period_from)),
                html_escape(fields.Date.to_string(period_to)),
            ),
            self._render_monthly_allowance_summary_html(period_from.replace(day=1)),
            '<div class="kv-allowance-matrix-scroll" tabindex="0">',
            '<table class="kv-allowance-matrix">',
            "<thead><tr>",
            '<th class="kv-allowance-matrix-type kv-sticky-col">Loại</th>',
        ]
        for work_date in dates:
            weekend_class = (
                " kv-allowance-matrix-weekend" if work_date.weekday() >= 5 else ""
            )
            parts.append(
                '<th class="kv-allowance-matrix-day%s" title="%s">%s</th>'
                % (
                    weekend_class,
                    html_escape(format_user_date(self.env, work_date)),
                    html_escape(str(work_date.day)),
                )
            )
        parts.append("</tr></thead><tbody>")
        if not type_keys:
            parts.append(
                '<tr><td colspan="%s" class="kv-allowance-empty">Không có loại phụ cấp tại bãi này.</td></tr>'
                % (len(dates) + 1)
            )
        else:
            for row_index, type_key in enumerate(type_keys):
                label = labels.get(type_key, type_key)
                row_class = (
                    "kv-allowance-matrix-row-even"
                    if row_index % 2
                    else "kv-allowance-matrix-row-odd"
                )
                parts.append('<tr class="%s">' % row_class)
                parts.append(
                    '<td class="kv-allowance-matrix-type kv-sticky-col">%s</td>'
                    % html_escape(label)
                )
                for work_date in dates:
                    weekend_class = (
                        " kv-allowance-matrix-weekend"
                        if work_date.weekday() >= 5
                        else ""
                    )
                    names = sorted(
                        matrix[type_key].get(work_date, []),
                        key=lambda item: item.casefold(),
                    )
                    cell = ", ".join(names)
                    parts.append(
                        '<td class="kv-allowance-matrix-cell%s">%s</td>'
                        % (weekend_class, html_escape(cell))
                    )
                parts.append("</tr>")
        parts.extend(["</tbody></table></div>"])

        parts.append('<h3 class="kv-allowance-rollup-title">Theo nhân viên</h3>')
        if not rollup:
            parts.append('<p class="kv-allowance-empty">Chưa ghi phụ cấp trong tháng này.</p>')
        else:
            parts.append('<div class="kv-allowance-rollup-scroll">')
            parts.append('<table class="kv-allowance-rollup-table">')
            parts.append(
                "<thead><tr>"
                '<th class="kv-allowance-rollup-col-name">Nhân viên</th>'
                '<th class="kv-allowance-rollup-col-detail">Tổng hợp</th>'
                "</tr></thead><tbody>"
            )
            rollup_rows = sorted(
                rollup.keys(),
                key=lambda eid: (rollup_names.get(eid, "").casefold(), eid),
            )
            for row_index, employee_id in enumerate(rollup_rows):
                segments = []
                for type_key in type_keys:
                    count = rollup[employee_id].get(type_key, 0)
                    if not count:
                        continue
                    segments.append(
                        "%s: %s ngày"
                        % (labels.get(type_key, type_key), count)
                    )
                for type_key in sorted(rollup[employee_id]):
                    if type_key in type_keys:
                        continue
                    count = rollup[employee_id][type_key]
                    segments.append(
                        "%s: %s ngày"
                        % (labels.get(type_key, type_key), count)
                    )
                row_class = (
                    "kv-allowance-rollup-row-even"
                    if row_index % 2
                    else "kv-allowance-rollup-row-odd"
                )
                parts.append('<tr class="%s">' % row_class)
                parts.append(
                    '<td class="kv-allowance-rollup-name">%s</td>'
                    % html_escape(rollup_names.get(employee_id, ""))
                )
                parts.append(
                    '<td class="kv-allowance-rollup-detail">%s</td>'
                    % html_escape(", ".join(segments))
                )
                parts.append("</tr>")
            parts.append("</tbody></table></div>")
        parts.append("</div>")
        return Markup("".join(parts))

    @api.model
    def _normalize_daily_allowance_lines(self, lines):
        """Drop blank rows and keep a single payload row per employee (last wins)."""
        if not isinstance(lines, list):
            raise UserError(self.env._("Danh sách phụ cấp không hợp lệ."))
        by_employee = {}
        for line in lines:
            if not isinstance(line, dict):
                raise UserError(self.env._("Danh sách phụ cấp không hợp lệ."))
            employee_id = int(line.get("employee_id") or 0)
            if not employee_id:
                continue
            by_employee[employee_id] = {
                "employee_id": employee_id,
                "allowance_type": line.get("allowance_type") or False,
            }
        return list(by_employee.values())

    @api.model
    def save_daily_allowances(self, department_id, work_date, lines, date_from=False, date_to=False):
        """Replace the day's allowances for this lot. Empty type clears the row.

        Returns the read-only summary HTML for ``date_from``..``date_to`` when
        those bounds are passed, so the Phụ cấp tab can refresh without a reload.
        """
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        work_date = fields.Date.to_date(work_date)
        if not work_date:
            raise UserError(self.env._("Chọn ngày cần ghi phụ cấp."))
        lines = self._normalize_daily_allowance_lines(lines)
        line_employee_ids = {line["employee_id"] for line in lines}
        probe = self.new({
            "department_id": department.id,
            "date_from": work_date,
            "date_to": work_date,
            "allowance_date": work_date,
        })
        worked = probe._employees_with_hours_on(work_date)
        eligible = set(self._allowance_eligible_employees(department).ids)
        Allowance = self.env["hr.attendance.daily.allowance"].sudo()
        existing = {
            record.employee_id.id: record
            for record in Allowance.search([
                ("department_id", "=", department.id),
                ("date", "=", work_date),
            ])
        }
        allowed_ids = (
            set(worked.ids) | set(existing) | eligible | line_employee_ids
        )
        for line in lines:
            employee_id = line["employee_id"]
            if employee_id not in allowed_ids:
                raise UserError(self.env._("Chọn nhân viên thuộc bãi này."))
            allowance_type = line["allowance_type"]
            current = existing.get(employee_id)
            if not allowance_type:
                if current:
                    current.unlink()
                continue
            if not current and employee_id not in eligible and employee_id not in worked.ids:
                raise UserError(self.env._("Chọn nhân viên thuộc bãi này."))
            self.env["hr.attendance.daily.allowance"]._check_type_for_department(
                allowance_type, department
            )
            if current:
                if current.allowance_type != allowance_type:
                    current.allowance_type = allowance_type
            else:
                Allowance.create({
                    "employee_id": employee_id,
                    "department_id": department.id,
                    "date": work_date,
                    "allowance_type": allowance_type,
                })
        if not (date_from and date_to):
            return True
        period_from = fields.Date.to_date(date_from)
        period_to = fields.Date.to_date(date_to)
        month_start = work_date.replace(day=1)
        grid_probe = self.new({
            "department_id": department.id,
            "date_from": period_from,
            "date_to": period_to,
            "allowance_month": month_start,
            "allowance_date": work_date,
        })
        return {
            "summary_html": self.render_allowance_summary(
                department.id, date_from, date_to
            ),
            "grid_html": str(grid_probe._render_allowance_grid_html()),
        }

    @api.model
    def save_monthly_allowance(self, department_id, month, employee_id, allowance_type):
        """Set or clear one employee's monthly allowance for a parking lot."""
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id or 0))
        )
        month_date = fields.Date.to_date(month) if month else False
        if not month_date:
            raise UserError(self.env._("Chọn tháng phụ cấp."))
        month_date = month_date.replace(day=1)
        employee = self.env["hr.employee"].browse(int(employee_id or 0)).exists()
        if not employee:
            raise UserError(self.env._("Chọn nhân viên thuộc bãi này."))
        Monthly = self._monthly_allowance_model().sudo()
        existing = Monthly.search([
            ("department_id", "=", department.id),
            ("month", "=", month_date),
            ("employee_id", "=", employee.id),
        ], limit=1)
        if not allowance_type:
            if existing:
                existing.unlink()
            return {
                "employee_id": employee.id,
                "month": fields.Date.to_string(month_date),
                "allowance_type": False,
                "label": "",
            }
        Allowance = self._allowance_model()
        Allowance._check_type_for_department(allowance_type, department)
        if not existing:
            eligible = set(self._allowance_eligible_employees(department).ids)
            site_department_ids = self._allowance_site_department_ids(department)
            if (
                employee.id not in eligible
                and employee.sudo().department_id.id not in site_department_ids
            ):
                raise UserError(self.env._("Chọn nhân viên thuộc bãi này."))
        if existing:
            if existing.allowance_type != allowance_type:
                existing.allowance_type = allowance_type
        else:
            Monthly.create({
                "employee_id": employee.id,
                "department_id": department.id,
                "month": month_date,
                "allowance_type": allowance_type,
            })
        labels = dict(Allowance._fields["allowance_type"].selection)
        return {
            "employee_id": employee.id,
            "month": fields.Date.to_string(month_date),
            "allowance_type": allowance_type,
            "label": labels.get(allowance_type, allowance_type),
        }

    def _render_monthly_allowance_summary_html(self, month):
        self.ensure_one()
        Monthly = self._monthly_allowance_model().sudo()
        labels = dict(self._allowance_model()._fields["allowance_type"].selection)
        records = Monthly.search([
            ("department_id", "=", self.department_id.id),
            ("month", "=", month),
        ], order="employee_id")
        records = records.sorted(
            lambda record: ((record.employee_id.sudo().name or "").casefold(), record.id)
        )
        parts = [
            '<div class="kv-allowance-monthly-summary">',
            '<h3 class="kv-allowance-rollup-title">Phụ cấp tháng %s</h3>'
            % html_escape(month.strftime("%m/%Y")),
        ]
        if not records:
            parts.append('<p class="kv-allowance-empty">Chưa ghi phụ cấp tháng.</p>')
        else:
            parts.extend([
                '<div class="kv-allowance-rollup-scroll">',
                '<table class="kv-allowance-rollup-table kv-allowance-monthly-table">',
                "<thead><tr>",
                '<th class="kv-allowance-rollup-col-name">Nhân viên</th>',
                '<th class="kv-allowance-rollup-col-detail">Phụ cấp</th>',
                "</tr></thead><tbody>",
            ])
            for index, record in enumerate(records):
                row_class = (
                    "kv-allowance-rollup-row-even"
                    if index % 2
                    else "kv-allowance-rollup-row-odd"
                )
                parts.append('<tr class="%s">' % row_class)
                parts.append(
                    '<td class="kv-allowance-rollup-name">%s</td>'
                    % html_escape(record.employee_id.sudo().name or "")
                )
                parts.append(
                    '<td class="kv-allowance-rollup-detail">%s</td>'
                    % html_escape(labels.get(record.allowance_type, record.allowance_type))
                )
                parts.append("</tr>")
            parts.append("</tbody></table></div>")
        parts.append("</div>")
        return Markup("".join(parts))

    @api.model
    def render_allowance_summary(self, department_id, date_from, date_to):
        """Read-only Phụ cấp tab for one lot and period. Used when the tab opens."""
        department = self._ensure_allowance_department(
            self.env["hr.department"].browse(int(department_id))
        )
        period_from = fields.Date.to_date(date_from)
        period_to = fields.Date.to_date(date_to)
        summary = self.new({
            "department_id": department.id,
            "date_from": period_from,
            "date_to": period_to,
            "allowance_month": period_from.replace(day=1) if period_from else False,
            "allowance_date": period_from,
        })
        return str(summary._render_allowance_summary_html())

    def _render_preview_html(self):
        self.ensure_one()
        payload = self._prepare_timesheet()
        dates = payload["dates"]
        site_totals = self._timesheet_site_totals(payload)
        start = payload["date_from"]
        end = payload["date_to"]
        if (
            start.year == end.year
            and start.month == end.month
            and start.day == 1
            and (end + timedelta(days=1)).month != end.month
        ):
            heading = "BẢNG CHẤM CÔNG NHÂN VIÊN THÁNG %s/%s" % (start.month, start.year)
        else:
            heading = "BẢNG CHẤM CÔNG NHÂN VIÊN"
        period = "( Từ Ngày %s đến %s )" % (
            format_user_date(self.env, start),
            format_user_date(self.env, end),
        )
        lot = "Bãi xe: %s" % (payload["department"].name or "")
        sections = (
            ("A", "Ca Ngày", "official_day", payload["official_day"]),
            ("B", "Ca Đêm", "official_night", payload["official_night"]),
            ("C", "Cơ động Ca Ngày", "mobile_day", payload["mobile_day"]),
            ("D", "Cơ động Ca Đêm", "mobile_night", payload["mobile_night"]),
            ("E", "Đến hỗ trợ Ca Ngày", "support_day", payload["support_day"]),
            ("F", "Đến hỗ trợ Ca Đêm", "support_night", payload["support_night"]),
        )
        summary_headers = (
            "Tổng giờ",
            "Chức vụ",
            "Bãi hỗ trợ",
            "Số ngày LV",
            "Giờ thường",
            "Tăng ca",
            "Phụ cấp",
        )
        col_count = 3 + len(dates) + len(summary_headers)
        monthly_month = payload.get("monthly_allowance_month")
        monthly_types = payload.get("monthly_allowance_types") or []

        parts = [
            '<div class="kv-timesheet-wrap" data-department-id="%s">'
            % int(payload["department"].id),
            '<div class="kv-timesheet-meta">',
            "<h2>%s</h2>" % html_escape(heading),
            "<p class=\"kv-timesheet-period\">%s</p>" % html_escape(period),
            "<p class=\"kv-timesheet-lot\">%s</p>" % html_escape(lot),
            "<p class=\"kv-timesheet-hint\">"
            "Kéo biểu tượng ⋮⋮ ở cột STT để đổi thứ tự trong từng nhóm; "
            "kéo trong khung bảng để xem ngày. Ô vàng = giờ lẻ (.5). "
            "Bấm ô giờ để mở ca trong ô đó. Chọn cột Phụ cấp để ghi phụ cấp tháng.</p>",
            '<div class="kv-timesheet-toolbar">',
            '<button type="button" class="btn btn-secondary btn-sm kv-timesheet-reset-order">Đặt lại thứ tự A→Z</button>',
            '<span class="kv-timesheet-order-status" aria-live="polite"></span>',
            '<span class="kv-timesheet-allowance-status" aria-live="polite"></span>',
            "</div>",
            "</div>",
            '<div class="kv-timesheet-scroll" tabindex="0">',
            '<table class="kv-timesheet">',
            "<thead>",
            "<tr>",
            '<th class="kv-sticky kv-sticky-0" rowspan="2">STT</th>',
            '<th class="kv-sticky kv-sticky-1" rowspan="2">Họ và tên</th>',
            '<th class="kv-sticky kv-sticky-2">Thứ</th>',
        ]
        for day in dates:
            parts.append(
                '<th class="kv-day">%s</th>' % html_escape(WEEKDAYS[day.weekday()])
            )
        for label in summary_headers:
            extra = " kv-allowance-col" if label == "Phụ cấp" else ""
            parts.append(
                '<th class="kv-summary%s" rowspan="2">%s</th>'
                % (extra, html_escape(label))
            )
        parts.extend([
            "</tr>",
            "<tr>",
            '<th class="kv-sticky kv-sticky-2">MSNV</th>',
        ])
        for day in dates:
            parts.append(
                '<th class="kv-day">%s</th>' % html_escape(day.strftime("%d"))
            )
        parts.extend(["</tr>", "</thead>", "<tbody>"])

        trailing = col_count - 3
        for letter, label, section_key, people in sections:
            parts.append('<tr class="kv-section" data-section="%s">' % html_escape(section_key))
            parts.append(
                '<td class="kv-sticky kv-sticky-0">%s</td>' % html_escape(letter)
            )
            parts.append(
                '<td class="kv-sticky kv-sticky-1">%s</td>' % html_escape(label)
            )
            parts.append('<td class="kv-sticky kv-sticky-2"></td>')
            if trailing:
                parts.append('<td colspan="%s"></td>' % trailing)
            parts.append("</tr>")
            if not people:
                parts.append('<tr class="kv-empty" data-section="%s">' % html_escape(section_key))
                parts.append('<td class="kv-sticky kv-sticky-0"></td>')
                parts.append(
                    '<td class="kv-sticky kv-sticky-1 kv-muted">Không có dữ liệu</td>'
                )
                parts.append('<td class="kv-sticky kv-sticky-2"></td>')
                if trailing:
                    parts.append('<td colspan="%s"></td>' % trailing)
                parts.append("</tr>")
                continue
            for sequence, person in enumerate(people, start=1):
                parts.append(
                    '<tr class="kv-person" data-section="%s" data-employee-id="%s">'
                    % (html_escape(section_key), int(person["employee"].id))
                )
                parts.append(
                    '<td class="kv-sticky kv-sticky-0 kv-num">'
                    '<span class="kv-drag-handle" title="Kéo để đổi thứ tự" role="button" tabindex="-1">⋮⋮</span>'
                    '<span class="kv-row-index">%s</span></td>' % sequence
                )
                parts.append(
                    '<td class="kv-sticky kv-sticky-1 kv-name">%s</td>'
                    % html_escape(person["name"])
                )
                parts.append(
                    '<td class="kv-sticky kv-sticky-2 kv-code">%s</td>'
                    % html_escape(person["code"])
                )
                for work_date, value, turn_ids in zip(
                    dates, person["days"], person["day_turns"]
                ):
                    parts.append(self._render_day_cell(value, work_date, turn_ids))
                parts.append(
                    '<td class="kv-summary kv-num kv-total">%s</td>'
                    % html_escape(self._format_hours(person["total"]))
                )
                parts.append(
                    '<td class="kv-summary kv-text">%s</td>' % html_escape(person["job"])
                )
                parts.append(
                    '<td class="kv-summary kv-text">%s</td>'
                    % html_escape(person["support_site"])
                )
                parts.append(
                    '<td class="kv-summary kv-num">%s</td>' % person["worked_days"]
                )
                parts.append(
                    '<td class="kv-summary kv-num">%s</td>'
                    % html_escape(self._format_hours(person["regular"]))
                )
                parts.append(
                    '<td class="kv-summary kv-num">%s</td>'
                    % html_escape(self._format_hours(person["overtime"]))
                )
                parts.append(
                    self._render_monthly_allowance_cell(person, monthly_month, monthly_types)
                )
                parts.append("</tr>")

        parts.append('<tr class="kv-site-total">')
        parts.append('<td class="kv-sticky kv-sticky-0"></td>')
        parts.append(
            '<td class="kv-sticky kv-sticky-1">Tổng cả bãi</td>'
        )
        parts.append('<td class="kv-sticky kv-sticky-2"></td>')
        for value in site_totals["days"]:
            css, text = self._day_cell_css(value)
            parts.append('<td class="%s">%s</td>' % (css, html_escape(text)))
        parts.append(
            '<td class="kv-summary kv-num kv-total">%s</td>'
            % html_escape(self._format_hours(site_totals["total"]) or "0")
        )
        parts.append('<td class="kv-summary"></td>')
        parts.append('<td class="kv-summary"></td>')
        parts.append('<td class="kv-summary"></td>')
        parts.append(
            '<td class="kv-summary kv-num">%s</td>'
            % html_escape(self._format_hours(site_totals["regular"]) or "0")
        )
        parts.append(
            '<td class="kv-summary kv-num">%s</td>'
            % html_escape(self._format_hours(site_totals["overtime"]) or "0")
        )
        parts.append('<td class="kv-summary kv-allowance-cell"></td>')
        parts.append("</tr>")

        parts.extend(["</tbody>", "</table>", "</div>", "</div>"])
        return Markup("".join(parts))

    def _render_xlsx(self):
        self.ensure_one()
        if not xlsxwriter:
            raise UserError(self.env._("Excel export is not available."))
        self._check_export()
        departments = self._export_departments()
        if not departments:
            raise UserError(self.env._("Choose the parking lot to export."))
        output = BytesIO()
        workbook = xlsxwriter.Workbook(output, {"in_memory": True})
        used_sheet_names = set()
        for department in departments:
            payload = self._prepare_timesheet_for_department(department)
            sheet_name = self._xlsx_sheet_name(payload["department"], used_sheet_names)
            sheet = workbook.add_worksheet(sheet_name)
            self._write_timesheet(workbook, sheet, payload)
        workbook.close()
        output.seek(0)
        return output.getvalue()

    def _write_timesheet(self, workbook, sheet, payload):
        dates = payload["dates"]
        day_start = 3
        day_end = day_start + len(dates) - 1
        columns = {
            "total": day_end + 1,
            "sign": day_end + 2,
            "role": day_end + 3,
            "note": day_end + 4,
            "site": day_end + 5,
            "shift": day_end + 6,
            "worked": day_end + 7,
            "regular": day_end + 8,
            "rest": day_end + 9,
            "day13": day_end + 10,
            "hour": day_end + 11,
            "holiday": day_end + 12,
            "tet": day_end + 13,
            "lot_review": day_end + 14,
            "hr_review": day_end + 15,
        }
        last_col = columns["hr_review"]
        title = workbook.add_format({
            "font_name": "Times New Roman", "bold": True, "font_size": 16,
            "align": "center", "valign": "vcenter",
        })
        subtitle = workbook.add_format({
            "font_name": "Times New Roman", "bold": True, "font_size": 14,
            "align": "center", "valign": "vcenter", "font_color": "#0070C0",
        })
        lot = workbook.add_format({
            "font_name": "Times New Roman", "bold": True, "font_size": 16,
            "align": "left", "valign": "vcenter", "font_color": "#0070C0",
        })
        banner = workbook.add_format({
            "font_name": "Times New Roman", "bold": True, "font_size": 11,
            "align": "center", "valign": "vcenter", "font_color": "#0070C0",
        })
        header = workbook.add_format(self._cell_style(bold=True, bg="#92D050", align="center", text_wrap=True, size=11))
        header_small = workbook.add_format(self._cell_style(bold=True, bg="#92D050", align="center", size=8))
        date_header = workbook.add_format(self._cell_style(bold=True, bg="#92D050", align="center", num_format="dd", size=11))
        section = workbook.add_format(self._cell_style(bold=True, bg="#D9EAD3", align="center", size=12))
        section_name = workbook.add_format(self._cell_style(bold=True, bg="#D9EAD3", align="left", size=12))
        name = workbook.add_format(self._cell_style(bold=True, align="left", size=12))
        center = workbook.add_format(self._cell_style(align="center", size=11))
        text = workbook.add_format(self._cell_style(align="left", size=11))
        hours = workbook.add_format(self._cell_style(align="center", num_format="0.##", size=12))
        hours_half = workbook.add_format(self._cell_style(
            align="center", num_format="0.##", size=12, bg="#FDE68A", bold=True,
        ))
        integer = workbook.add_format(self._cell_style(align="center", num_format="0", size=12))

        start = payload["date_from"]
        end = payload["date_to"]
        if start.year == end.year and start.month == end.month and start.day == 1 and (end + timedelta(days=1)).month != end.month:
            heading = "BẢNG CHẤM CÔNG NHÂN VIÊN THÁNG %s/%s" % (start.month, start.year)
        else:
            heading = "BẢNG CHẤM CÔNG NHÂN VIÊN"
        sheet.merge_range(0, 0, 0, last_col, heading, title)
        sheet.merge_range(1, 0, 1, last_col, "( Từ Ngày %s đến %s )" % (
            format_user_date(self.env, start), format_user_date(self.env, end),
        ), subtitle)
        site_totals = self._timesheet_site_totals(payload)
        sheet.merge_range(2, 0, 2, last_col, "Bãi xe: %s" % (payload["department"].name or ""), lot)
        sheet.merge_range(3, 0, 3, columns["sign"], "Phần in ra cho Nhân viên ký xác nhận", banner)
        sheet.merge_range(3, columns["role"], 3, columns["shift"], "Phần nhập của Quản lý Bãi xe", banner)
        sheet.merge_range(3, columns["worked"], 3, last_col, "Phần nhập của Phòng HCNS", banner)
        sheet.set_row(0, 22)
        sheet.set_row(1, 20)
        sheet.set_row(2, 22)
        sheet.set_row(4, 22)
        sheet.set_row(5, 48)

        sheet.merge_range(4, 0, 5, 0, "STT", header)
        sheet.merge_range(4, 1, 5, 1, "HỌ VÀ TÊN", header)
        sheet.write(4, 2, "Thứ", header)
        sheet.write(5, 2, "MSNV", header)
        for index, day in enumerate(dates):
            col = day_start + index
            sheet.write(4, col, WEEKDAYS[day.weekday()], header_small)
            sheet.write_datetime(5, col, fields.Date.to_date(day), date_header)
        sheet.merge_range(4, columns["total"], 5, columns["total"], "Tổng giờ Công", header)
        sheet.merge_range(4, columns["sign"], 5, columns["sign"], "NV Ký Xác nhận", header)
        sheet.merge_range(4, columns["role"], 4, columns["shift"], "Thông tin Tham chiếu", header)
        sheet.write(5, columns["role"], "Đối tượng / Chức vụ", header)
        sheet.write(5, columns["note"], "Ghi chú Phụ Cấp", header)
        sheet.write(5, columns["site"], "Bãi xe\n(chỉ ghi khi có NV đến hỗ trợ)", header)
        sheet.write(5, columns["shift"], "Ca làm việc", header)
        sheet.merge_range(4, columns["worked"], 4, columns["tet"], "Giờ công (h)", header)
        sheet.write(5, columns["worked"], "Tổng số ngày\nLàm việc trong tháng", header)
        sheet.write(5, columns["regular"], "Giờ công thường\n1.0", header)
        sheet.write(5, columns["rest"], "Số ngày tăng ca ngày nghỉ", header)
        sheet.write(5, columns["day13"], "Tăng ca\nngày 1.3", header)
        sheet.write(5, columns["hour"], "Tăng ca\ngiờ 1.5", header)
        sheet.write(5, columns["holiday"], "Tăng ca\nLễ 2.0", header)
        sheet.write(5, columns["tet"], "Tăng ca\ntết 3.0", header)
        sheet.merge_range(4, columns["lot_review"], 4, columns["hr_review"], "Đánh giá", header)
        sheet.write(5, columns["lot_review"], "Bãi xe\nĐánh giá", header)
        sheet.write(5, columns["hr_review"], "P. Nhân sự\nđánh giá", header)

        sheet.set_column(0, 0, 6)
        sheet.set_column(1, 1, 32)
        sheet.set_column(2, 2, 14)
        sheet.set_column(day_start, day_end, 6)
        sheet.set_column(columns["total"], last_col, 14)
        sheet.set_column(columns["note"], columns["note"], 18)
        sheet.freeze_panes(6, 3)
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(4, 5)
        sheet.set_paper(9)

        sections = (
            ("A", "Ca Ngày", payload["official_day"]),
            ("B", "Ca Đêm", payload["official_night"]),
            ("C", "Cơ động Ca Ngày", payload["mobile_day"]),
            ("D", "Cơ động Ca Đêm", payload["mobile_night"]),
            ("E", "Đến hỗ trợ Ca Ngày", payload["support_day"]),
            ("F", "Đến hỗ trợ Ca Đêm", payload["support_night"]),
        )
        total_row_style = workbook.add_format(self._cell_style(
            bold=True, bg="#FFF2CC", align="center", num_format="0.##", size=12,
        ))
        total_name_style = workbook.add_format(self._cell_style(
            bold=True, bg="#FFF2CC", align="left", size=12,
        ))
        row = 6
        for letter, label, people in sections:
            for col in range(last_col + 1):
                sheet.write_blank(row, col, None, section)
            sheet.write(row, 0, letter, section)
            sheet.write(row, 1, label, section_name)
            row += 1
            for sequence, person in enumerate(people, start=1):
                sheet.write_number(row, 0, sequence, center)
                sheet.write(row, 1, person["name"], name)
                sheet.write(row, 2, person["code"], center)
                for index, value in enumerate(person["days"]):
                    if float_is_zero(value, precision_digits=2):
                        sheet.write_blank(row, day_start + index, None, hours)
                    else:
                        style = hours_half if self._is_half_hour(value) else hours
                        sheet.write_number(row, day_start + index, value, style)
                sheet.write_number(row, columns["total"], person["total"], hours)
                sheet.write_blank(row, columns["sign"], None, center)
                sheet.write(row, columns["role"], person["job"], text)
                sheet.write(
                    row,
                    columns["note"],
                    person.get("monthly_allowance_label") or "",
                    text,
                )
                sheet.write(row, columns["site"], person["support_site"], text)
                sheet.write(row, columns["shift"], person["shift"], center)
                sheet.write_number(row, columns["worked"], person["worked_days"], integer)
                sheet.write_number(row, columns["regular"], person["regular"], hours)
                for key in ("rest", "day13", "holiday", "tet", "lot_review", "hr_review"):
                    sheet.write_blank(row, columns[key], None, center)
                sheet.write_number(row, columns["hour"], person["overtime"], hours)
                row += 1

        for col in range(last_col + 1):
            sheet.write_blank(row, col, None, total_row_style)
        sheet.write(row, 1, "Tổng cả bãi", total_name_style)
        total_half_style = workbook.add_format(self._cell_style(
            bold=True, bg="#FDE68A", align="center", num_format="0.##", size=12,
        ))
        for index, value in enumerate(site_totals["days"]):
            if float_is_zero(value, precision_digits=2):
                sheet.write_blank(row, day_start + index, None, total_row_style)
            elif self._is_half_hour(value):
                sheet.write_number(row, day_start + index, value, total_half_style)
            else:
                sheet.write_number(row, day_start + index, value, total_row_style)
        sheet.write_number(row, columns["total"], site_totals["total"], total_row_style)
        sheet.write_number(row, columns["regular"], site_totals["regular"], total_row_style)
        sheet.write_number(row, columns["hour"], site_totals["overtime"], total_row_style)

    @api.model
    def _cell_style(self, bold=False, bg=None, align="center", font_color="#000000", text_wrap=False, num_format=None, size=11):
        style = {
            "font_name": "Times New Roman",
            "font_size": size,
            "bold": bold,
            "align": align,
            "valign": "vcenter",
            "font_color": font_color,
            "border": 1,
            "text_wrap": text_wrap,
        }
        if bg:
            style["bg_color"] = bg
        if num_format:
            style["num_format"] = num_format
        return style
