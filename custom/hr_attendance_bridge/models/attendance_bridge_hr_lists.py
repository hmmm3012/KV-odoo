# -*- coding: utf-8 -*-

from odoo import api, fields, models

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError

MAX_EMPLOYEE_ROWS = 50
HR_LIST_DEFAULT_LIMIT = 100
HR_LIST_MAX_LIMIT = 200
HR_LIST_MAX_DAYS = 366


class HrAttendanceBridgeHrLists(models.AbstractModel):
    """Former employees, birthdays and contract end dates, for HR users only.

    Employees are searched as the user, so company and department limits apply.
    """

    _inherit = "hr.attendance.bridge"

    # -- rights ---------------------------------------------------------
    @api.model
    def _is_hr_user(self):
        user = self.env.user
        return user.has_group("hr.group_hr_user") or user.has_group("base.group_system")

    # -- request --------------------------------------------------------
    @api.model
    def _flag(self, args, key):
        value = str(args.get(key) or "0").strip().lower()
        if value in ("1", "true"):
            return True
        if value in ("0", "false"):
            return False
        raise BridgeHttpError(400, "invalid_input", f"{key} must be 1 or 0.")

    @api.model
    def _hr_list_range(self, args):
        date_from = self._parse_date(args.get("date_from"), "date_from")
        date_to = self._parse_date(args.get("date_to"), "date_to")
        if date_to < date_from:
            raise BridgeHttpError(400, "invalid_input", "date_to is before date_from.")
        if (date_to - date_from).days + 1 > HR_LIST_MAX_DAYS:
            raise BridgeHttpError(
                400, "invalid_input", f"Read at most {HR_LIST_MAX_DAYS} days at a time."
            )
        return date_from, date_to

    @api.model
    def _hr_list_employees(self, args):
        """(employees in scope, whether former ones are included)."""
        former = self._flag(args, "include_former")
        domain = []
        # An HR user needs no attendance role here. for_write: a name shared by two
        # units is asked back instead of dropping the one without shifts.
        department = self.with_context(bridge_hr_units=True)._department(
            self.env, args.get("yard"), for_write=True
        )
        if department:
            domain.append(("department_id", "child_of", department.id))
        Employee = self.env["hr.employee"].with_context(active_test=not former)
        return Employee.search(domain), former

    @api.model
    def _hr_list_page(self, args, key, rows, former):
        """One page of [(sort key, employee, extra fields)]."""
        limit = min(
            self._yard_queue_limit(args.get("limit") or HR_LIST_DEFAULT_LIMIT),
            HR_LIST_MAX_LIMIT,
        )
        offset = self._yard_queue_offset(args.get("offset"))
        rows = sorted(rows, key=lambda row: (row[0], row[1].name or "", row[1].id))
        end = offset + limit
        truncated = len(rows) > end
        return {
            key: [
                {**self._hr_list_person(employee, former), **extra}
                for _order, employee, extra in rows[offset:end]
            ],
            "total": len(rows),
            "truncated": truncated,
            "offset": offset,
            "next_offset": end if truncated else None,
        }

    @api.model
    def _hr_list_person(self, employee, former):
        person = {
            "name": employee.name or "",
            "emp_code": employee.emp_code or "",
            "department": employee.sudo().department_id.name or "",
        }
        if former:
            person["status"] = "working" if employee.active else "left"
        return person

    # -- former employees -----------------------------------------------
    @api.model
    def _lookup_employees_with_former(self, args):
        allowed = self._is_hr_user()
        found = self._employees(self.env, args)
        if allowed:
            everyone = self.env["hr.employee"].with_context(active_test=False)
            code = (args.get("emp_code") or "").strip()
            field, text = ("emp_code", code) if code else ("name", args["name"].strip())
            # Working people first, so former ones never push them off the list.
            found |= everyone.search(
                [(field, "ilike", text), ("active", "=", False)],
                limit=MAX_EMPLOYEE_ROWS + 1,
            )
        return {
            "employees": [
                {
                    **self._hr_list_person(employee, True),
                    "job": employee.sudo().job_id.name or "",
                }
                for employee in found[:MAX_EMPLOYEE_ROWS]
            ],
            "former_included": allowed,
            "truncated": len(found) > MAX_EMPLOYEE_ROWS,
        }

    # -- birthdays ------------------------------------------------------
    @api.model
    def _birthday_in(self, birthday, date_from, date_to):
        """The day this birthday falls on inside the range, or False."""
        for year in range(date_from.year, date_to.year + 1):
            try:
                day = birthday.replace(year=year)
            except ValueError:  # 29 February in a year without it
                day = birthday.replace(year=year, day=28)
            if date_from <= day <= date_to:
                return day
        return False

    @api.model
    def lookup_birthdays(self, args):
        if not self._is_hr_user():
            raise BridgeHttpError(403, "hr_only", "Chỉ nhân sự được xem ngày sinh.")
        month = str(args.get("month") or "").strip()
        if month:
            if args.get("date_from") or args.get("date_to"):
                raise BridgeHttpError(
                    400, "invalid_input", "Use month, or date_from and date_to."
                )
            if not month.isdigit() or not 1 <= int(month) <= 12:
                raise BridgeHttpError(400, "invalid_input", "month must be 1 to 12.")
        else:
            date_from, date_to = self._hr_list_range(args)
        employees, former = self._hr_list_employees(args)
        rows = []
        missing = 0
        for employee in employees:
            birthday = employee.birthday
            if not birthday:
                missing += 1
                continue
            if month:
                order = birthday.month == int(month) and birthday.day
            else:
                order = self._birthday_in(birthday, date_from, date_to)
            if order:
                rows.append((order, employee, {"birthday": fields.Date.to_string(birthday)}))
        return {
            **self._hr_list_page(args, "birthdays", rows, former),
            "without_birthday": missing,
        }

    # -- contract end dates ---------------------------------------------
    @api.model
    def lookup_contracts_ending(self, args):
        if not self._can_read_contracts():
            raise BridgeHttpError(
                403, "hr_only", "Chỉ nhân sự có quyền quản lý hợp đồng được xem hạn hợp đồng."
            )
        if args.get("date"):
            if args.get("date_from") or args.get("date_to"):
                raise BridgeHttpError(
                    400, "invalid_input", "Use date, or date_from and date_to."
                )
            date_from = date_to = self._parse_date(args.get("date"))
        else:
            date_from, date_to = self._hr_list_range(args)
        employees, former = self._hr_list_employees(args)
        # sudo: a newer contract in a department this user cannot read must still
        # hide the older one. Only people the user can read are looked up.
        versions = self.env["hr.version"].sudo().search(
            [("employee_id", "in", employees.ids), ("contract_date_start", "!=", False)],
            order="contract_date_start desc, date_version desc, id desc",
        )
        latest = {}
        for version in versions:
            latest.setdefault(version.employee_id.id, version.contract_date_end)
        rows = [
            (end, employee, {"contract_end": fields.Date.to_string(end)})
            for employee in employees
            if (end := latest.get(employee.id)) and date_from <= end <= date_to
        ]
        return {
            **self._hr_list_page(args, "contracts", rows, former),
            "without_end_date": sum(not end for end in latest.values()),
            "without_contract": len(employees) - len(latest),
        }
