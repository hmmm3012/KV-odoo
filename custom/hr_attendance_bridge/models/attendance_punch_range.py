# -*- coding: utf-8 -*-

from datetime import timedelta

import pytz

from odoo import api, models
from odoo.fields import Domain
from odoo.osv import expression

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    PORTAL_TZ,
    BridgeHttpError,
)

# 62 days like the timesheet export, plus one: the caller reads one extra day so
# a night shift that starts late after midnight is not lost.
MAX_PUNCH_RANGE_DAYS = 63
MAX_PUNCH_RANGE_ROWS = 10000


class HrAttendanceBridgePunchRange(models.AbstractModel):
    _inherit = "hr.attendance.bridge"

    @api.model
    def _format_local_minute(self, value):
        if not value:
            return ""
        return pytz.UTC.localize(value).astimezone(PORTAL_TZ).strftime("%Y-%m-%dT%H:%M")

    @api.model
    def _punch_range_request(self, args):
        date_from = self._parse_date(args.get("date_from"), "date_from")
        date_to = self._parse_date(args.get("date_to"), "date_to")
        if date_to < date_from:
            raise BridgeHttpError(400, "invalid_input", "date_to is before date_from.")
        if (date_to - date_from).days + 1 > MAX_PUNCH_RANGE_DAYS:
            raise BridgeHttpError(
                400, "invalid_input", f"Read at most {MAX_PUNCH_RANGE_DAYS} days at a time."
            )
        return date_from, date_to

    @api.model
    def _punch_range_time_domain(self, date_from, date_to):
        start = self._local_day_bounds(date_from)[0]
        end = self._local_day_bounds(date_to)[1]
        return expression.OR(
            [
                [("effective_check_in", ">=", start), ("effective_check_in", "<", end)],
                [
                    ("effective_check_in", "=", False),
                    ("check_in", ">=", start),
                    ("check_in", "<", end),
                ],
            ]
        )

    @api.model
    def _punch_out_source(self, attendance):
        """How the check-out time was obtained.

        ``manual`` is a time a manager entered or one Odoo derived from the
        recognized hours of an open shift, so it does not prove when the
        employee left. ``corrected`` is an approved boundary correction.
        """
        if attendance.effective_check_out:
            return "corrected"
        if not attendance.check_out:
            return ""
        return "manual" if attendance.out_mode == "manual" else "punch"

    @api.model
    def _is_support_shift(self, attendance, home):
        """The shift belongs to a lot other than the employee's own department.

        Same owner as the timesheet: ``validating_department_id``. Staff of a
        ``timesheet_home_and_punch`` department work at changing lots, so their
        shifts elsewhere are their normal work.
        """
        lot = attendance.validating_department_id
        if not lot or not home or lot == home or home.timesheet_home_and_punch:
            return False
        return not (
            (lot.parent_path or "").startswith(home.parent_path or "-")
            or (home.parent_path or "").startswith(lot.parent_path or "-")
        )

    @api.model
    def _unit_staff(self, department_ids):
        """Active staff of a unit the user was already allowed to choose.

        The user's record rules still apply. Not a plain search as the user:
        like departments, employees are closed to the attendance officer group
        alone, and that group may read the unit's timesheet.
        """
        rules = (
            self.env["ir.rule"]
            .with_user(self.env.user)
            ._compute_domain("hr.employee", "read")
        )
        staff = self.env["hr.employee"].sudo().search(
            Domain(rules) & Domain("department_id", "in", department_ids)
        )
        return staff.sudo(False)

    @api.model
    def _fully_readable_ids(self, employees):
        """Employees whose every shift the record rules let this user read.

        For anyone else a day without a visible shift proves nothing, so the
        caller must not count it. This looks only at the user's own rights and
        never at hidden rows, so the answer reveals nothing about them.
        """
        user = self.env.user
        department_ids = user._hr_site_captain_department_ids()
        if department_ids:
            employees = employees.filtered(
                lambda employee: employee.department_id.id in department_ids
            )
        if not (
            user.has_group("hr_attendance.group_hr_attendance_manager")
            or (
                department_ids
                and user.has_group(
                    "hr_attendance_portal.group_hr_attendance_site_captain"
                )
            )
        ):
            # Odoo lets an officer read only the employees they manage.
            employees = employees.filtered(
                lambda employee: user in (employee.attendance_manager_id, employee.user_id)
            )
        return set(employees.ids)

    @api.model
    def lookup_punch_range(self, args):
        """Every shift of a lot or of the matched employees over a date range.

        Reads run as the delegated user, so record rules decide the rows. One
        call replaces one /attendance/shifts call per person per day.
        """
        date_from, date_to = self._punch_range_request(args)
        by_person = bool(
            (args.get("emp_code") or "").strip() or (args.get("name") or "").strip()
        )
        yard = (args.get("yard") or "").strip()
        matched = self._employees(self.env, args)
        if by_person and not matched:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy nhân viên.")
        # One person's own department settles a name that several units share.
        person = matched if len(matched) == 1 else None
        department = self.env["hr.department"].browse()
        if yard or not by_person:
            yard = self._default_yard_name(self.env, yard)
            department = self._department(self.env, yard, person)

        Employee = self.env["hr.employee"]
        department_ids = (
            self.env["hr.department"].sudo().search([("id", "child_of", department.id)]).ids
            if department
            else []
        )
        roster = self._unit_staff(department_ids) if department else Employee.browse()
        domain = [self._punch_range_time_domain(date_from, date_to)]
        if by_person:
            domain.append([("employee_id", "in", matched.ids)])
            roster = matched & roster if department else matched
        if department:
            # Lot staff wherever they worked, plus visitors who worked here.
            domain.append(
                expression.OR(
                    [
                        [("employee_id", "in", roster.ids)],
                        self._department_attendance_domain(self.env, department),
                    ]
                )
            )
        records = self.env["hr.attendance"].search(
            expression.AND(domain),
            limit=MAX_PUNCH_RANGE_ROWS + 1,
            order="check_in, id",
        )
        if len(records) > MAX_PUNCH_RANGE_ROWS:
            raise BridgeHttpError(
                400,
                "invalid_input",
                "Quá nhiều ca trong khoảng này; hãy chọn một bãi hoặc khoảng ngày ngắn hơn.",
            )

        # The rows are already limited by the user's record rules. Labels and
        # the home department (on hr.version) are not readable by captains.
        visible = records.sudo()
        people = roster.sudo() | visible.employee_id
        first_check_in = {
            employee.id: moment
            for employee, moment in self.env["hr.attendance"]._read_group(
                [("employee_id", "in", people.ids)], ["employee_id"], ["check_in:min"]
            )
        }
        roster_ids = self._fully_readable_ids(roster.sudo().filtered("active"))
        unit = (
            {"unit": self._unit_payload(self.env, department, yard, person)}
            if department
            else {}
        )
        return {
            **unit,
            "yard": department.sudo().name if department else "",
            "date_from": args.get("date_from"),
            "date_to": args.get("date_to"),
            "people": [
                {
                    "employee_id": employee.id,
                    "emp_code": employee.emp_code or "",
                    "name": employee.name or "",
                    "department": employee.department_id.name or "",
                    "on_roster": employee.id in roster_ids,
                    "first_shift_date": self._format_local_minute(
                        first_check_in.get(employee.id)
                    )[:10],
                }
                for employee in people
            ],
            "shifts": [
                {
                    "employee_id": attendance.employee_id.id,
                    "check_in": self._format_local_minute(
                        attendance.effective_check_in or attendance.check_in
                    ),
                    "check_out": self._format_local_minute(
                        attendance.effective_check_out or attendance.check_out
                    ),
                    "out_source": self._punch_out_source(attendance),
                    "yard": attendance.validating_department_id.name or "",
                    "support": self._is_support_shift(
                        attendance, attendance.employee_id.department_id
                    ),
                    "denied": attendance.session_state == "denied",
                }
                for attendance in visible
            ],
        }
