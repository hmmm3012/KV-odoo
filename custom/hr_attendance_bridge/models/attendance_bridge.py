# -*- coding: utf-8 -*-

import base64
import hashlib
import hmac
import json
import math
import os
import re
import time
from datetime import datetime, timedelta

import pytz
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import float_compare

PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
ICP_JWT_SECRET = "hr_attendance_bridge.jwt_secret"
PROPOSAL_TTL_MINUTES = 30

ACTION_METHODS = {
    "attendance.reduce_regular": "action_reduce_regular",
    "attendance.captain_overtime": "action_captain_overtime",
}

TIMESHEET_SECTIONS = (
    ("official_day", "Ca Ngày"),
    ("official_night", "Ca Đêm"),
    ("mobile_day", "Cơ động Ca Ngày"),
    ("mobile_night", "Cơ động Ca Đêm"),
    ("support_day", "Đến hỗ trợ Ca Ngày"),
    ("support_night", "Đến hỗ trợ Ca Đêm"),
)


class BridgeHttpError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class HrAttendanceBridge(models.AbstractModel):
    _name = "hr.attendance.bridge"
    _description = "HTTP bridge for the external Odoo attendance agent"

    # -- authentication -------------------------------------------------
    @api.model
    def _secret(self):
        secret = (os.environ.get("ODOO_AGENT_TOKEN_SECRET") or "").strip()
        if not secret:
            secret = (
                self.env["ir.config_parameter"].sudo().get_param(ICP_JWT_SECRET) or ""
            ).strip()
        return secret

    @api.model
    def verify_token(self, raw):
        secret = self._secret()
        if not secret or not isinstance(raw, str):
            return None
        parts = raw.split(".")
        if len(parts) != 3 or any(not part for part in parts):
            return None
        header_part, payload_part, signature_part = parts

        def decode_json(part):
            try:
                padded = part + "=" * (-len(part) % 4)
                return json.loads(base64.urlsafe_b64decode(padded))
            except Exception:
                return None

        header = decode_json(header_part)
        if not isinstance(header, dict) or header.get("alg") != "HS256":
            return None
        try:
            padded = signature_part + "=" * (-len(signature_part) % 4)
            actual = base64.urlsafe_b64decode(padded)
        except Exception:
            return None
        expected = hmac.new(
            secret.encode("utf-8"),
            f"{header_part}.{payload_part}".encode("utf-8"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(actual, expected):
            return None

        payload = decode_json(payload_part)
        if not isinstance(payload, dict):
            return None
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            return None
        if not math.isfinite(exp) or exp <= time.time():
            return None
        if payload.get("aud") != "odoo-agent":
            return None
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            return None
        uid = payload.get("odoo_uid")
        if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
            return None
        return {"sub": sub, "aud": "odoo-agent", "exp": exp, "odoo_uid": uid}

    # -- parsing / scope ------------------------------------------------
    @api.model
    def _parse_date(self, value, label="date"):
        if not isinstance(value, str):
            raise BridgeHttpError(400, "invalid_input", f"{label} must be YYYY-MM-DD.")
        value = value.strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", value):
            raise BridgeHttpError(400, "invalid_input", f"{label} must be YYYY-MM-DD.")
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be YYYY-MM-DD."
            ) from None

    @api.model
    def _local_day_bounds(self, day):
        start_local = PORTAL_TZ.localize(datetime.combine(day, datetime.min.time()))
        end_local = start_local + timedelta(days=1)
        return (
            start_local.astimezone(pytz.UTC).replace(tzinfo=None),
            end_local.astimezone(pytz.UTC).replace(tzinfo=None),
        )

    @api.model
    def _format_dt(self, value):
        if not value:
            return ""
        return pytz.UTC.localize(value).astimezone(PORTAL_TZ).strftime("%d/%m/%Y %H:%M")

    @api.model
    def _employees(self, env, args):
        emp_code = (args.get("emp_code") or "").strip()
        name = (args.get("name") or "").strip()
        if emp_code:
            domain = [("emp_code", "ilike", emp_code)]
        elif name:
            domain = [("name", "ilike", name)]
        else:
            return env["hr.employee"].browse()
        return env["hr.employee"].search(domain, limit=50)

    @api.model
    def _check_department_access(self, env, department):
        user = env.user
        if user.has_group("hr_attendance.group_hr_attendance_officer") or user.has_group(
            "base.group_system"
        ):
            return
        if user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            allowed = set(user._hr_site_captain_department_ids())
            if department.id not in allowed:
                raise BridgeHttpError(
                    403, "forbidden", "Bãi ngoài quyền của user."
                )
            return
        raise BridgeHttpError(403, "forbidden", "User không có quyền đọc chấm công.")

    @api.model
    def _department(self, env, yard):
        if not yard or not str(yard).strip():
            return env["hr.department"].browse()
        yard = str(yard).strip()
        Dept = env["hr.department"].sudo()
        company_ids = list(env.companies.ids or [env.company.id])
        company_filter = [("company_id", "in", company_ids + [False])]

        def find(domain):
            return Dept.search(domain + company_filter, limit=1)

        department = find([("name", "=ilike", yard)])
        if not department:
            department = find([("attendance_location_id.name", "=ilike", yard)])
        if not department:
            department = find(
                [
                    "|",
                    ("name", "ilike", yard),
                    ("attendance_location_id.name", "ilike", yard),
                ]
            )
        if not department:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy bãi (yard).")
        self._check_department_access(env, department)
        return department

    @api.model
    def _department_attendance_domain(self, env, department):
        dept_ids = (
            env["hr.department"].sudo().search([("id", "child_of", department.id)]).ids
        )
        locations = env["hr.department"].sudo().browse(dept_ids).mapped(
            "attendance_location_id"
        )
        location_ids = locations.ids
        clauses = [
            [("validating_department_id", "in", dept_ids)],
            [("in_department_id", "in", dept_ids)],
            [("out_department_id", "in", dept_ids)],
        ]
        if location_ids:
            clauses.extend(
                [
                    [("in_location_id", "in", location_ids)],
                    [("out_location_id", "in", location_ids)],
                ]
            )
        return expression.OR(clauses)

    @api.model
    def _attendance_domain(self, env, day, employees, department=None, queue=None):
        start, end = self._local_day_bounds(day)
        parts = [
            expression.OR(
                [
                    [
                        ("effective_check_in", "!=", False),
                        ("effective_check_in", ">=", start),
                        ("effective_check_in", "<", end),
                    ],
                    [
                        ("effective_check_in", "=", False),
                        ("check_in", ">=", start),
                        ("check_in", "<", end),
                    ],
                ]
            )
        ]
        if employees is not None:
            if not employees:
                raise BridgeHttpError(400, "invalid_input", "Không tìm thấy nhân viên.")
            parts.append([("employee_id", "in", employees.ids)])
        if department:
            parts.append(self._department_attendance_domain(env, department))
        if queue and str(queue).strip():
            parts.append([("session_state", "!=", "closed")])
            parts.append(
                [
                    "|",
                    ("session_state", "=", "pending_review"),
                    ("exception_code", "=", "missing_checkout"),
                ]
            )
            parts.append([("captain_owns_validating_lot", "=", True)])
        return expression.AND(parts)

    # -- serialization --------------------------------------------------
    @api.model
    def _attendance_local_day(self, attendance):
        start = attendance.effective_check_in or attendance.check_in
        if not start:
            return False
        return self.env["hr.attendance"]._local_day(start)

    @api.model
    def _edit_block_reason(self, attendance):
        if attendance.session_state == "closed":
            return "Ca đã đóng."
        if attendance.session_state == "denied":
            return "Ca đã bị từ chối."
        if not attendance.can_decide_session:
            return "Bạn không được sửa ca này (ngoài bãi hoặc cửa sổ sửa)."
        return ""

    @api.model
    def _serialize_attendance(self, env, attendance):
        Timesheet = env["hr.attendance.timesheet.wizard"]
        regular, overtime = Timesheet._timesheet_hours(attendance)
        company = attendance.employee_id.company_id or env.company
        standard = attendance.standard_hours or company.attendance_standard_hours or 8.0
        department = attendance.validating_department_id
        work_date = self._attendance_local_day(attendance)
        employee = attendance.employee_id
        return {
            "attendance_id": attendance.id,
            "emp_code": employee.emp_code or "",
            "name": employee.name or "",
            "employee_name": employee.name or "",
            "date": fields.Date.to_string(work_date) if work_date else "",
            "work_date": fields.Date.to_string(work_date) if work_date else "",
            "yard": department.sudo().name if department else "",
            "status": attendance.session_state or "",
            "session_state": attendance.session_state or "",
            "overtime_state": attendance.overtime_state or "",
            "standard_hours": standard,
            "recognized_hours": attendance.recognized_regular_hours or 0.0,
            "wage_hours": regular,
            "overtime_hours": overtime,
            "payroll_regular_hours": attendance.payroll_regular_hours or 0.0,
            "payroll_overtime_hours": attendance.payroll_overtime_hours or 0.0,
            "overtime_candidate_hours": attendance.overtime_candidate_hours or 0.0,
            "check_in": self._format_dt(attendance.check_in),
            "check_out": self._format_dt(attendance.check_out),
            "effective_check_in": self._format_dt(
                attendance.effective_check_in or attendance.check_in
            ),
            "effective_check_out": self._format_dt(
                attendance.effective_check_out or attendance.check_out
            ),
            "edit_block_reason": self._edit_block_reason(attendance),
            "can_decide_session": bool(attendance.can_decide_session),
            "can_review_overtime": bool(attendance.can_review_overtime),
        }

    @api.model
    def _resolve_one_attendance(self, env, args):
        emp_code = (args.get("emp_code") or "").strip()
        name = (args.get("name") or "").strip()
        if not emp_code and not name:
            raise BridgeHttpError(
                400, "invalid_input", "emp_code or name is required."
            )
        day = self._parse_date(args.get("date"))
        employees = self._employees(env, args)
        if not employees:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy nhân viên.")
        department = self._department(env, args.get("yard"))
        domain = self._attendance_domain(
            env, day, employees, department, args.get("queue")
        )
        records = env["hr.attendance"].search(
            domain, limit=25, order="check_in desc, id desc"
        )
        if not records:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy ca chấm công.")
        if len(records) > 1:
            raise BridgeHttpError(
                400,
                "invalid_input",
                "Có nhiều ca khớp; cần lọc thêm theo bãi hoặc ngày.",
            )
        return records

    # -- read endpoints -------------------------------------------------
    @api.model
    def lookup_shifts(self, args):
        emp_code = (args.get("emp_code") or "").strip()
        name = (args.get("name") or "").strip()
        if not emp_code and not name:
            raise BridgeHttpError(
                400, "invalid_input", "emp_code or name is required."
            )
        day = self._parse_date(args.get("date"))
        employees = self._employees(self.env, args)
        if not employees:
            return {"shifts": []}
        department = self._department(self.env, args.get("yard"))
        domain = self._attendance_domain(
            self.env, day, employees, department, args.get("queue")
        )
        records = self.env["hr.attendance"].search(
            domain, limit=25, order="check_in desc, id desc"
        )
        return {
            "shifts": [self._serialize_attendance(self.env, record) for record in records]
        }

    @api.model
    def lookup_shift_detail(self, args):
        attendance = self._resolve_one_attendance(self.env, args)
        return {"detail": self._serialize_attendance(self.env, attendance)}

    @api.model
    def _serialize_timesheet_row(self, row):
        employee = row.get("employee")
        return {
            "employee_id": employee.id if employee else 0,
            "emp_code": row.get("code") or "",
            "name": row.get("name") or "",
            "job": row.get("job") or "",
            "support_site": row.get("support_site") or "",
            "shift": row.get("shift") or "",
            "days": [float(value or 0.0) for value in (row.get("days") or [])],
            "total": float(row.get("total") or 0.0),
            "regular": float(row.get("regular") or 0.0),
            "overtime": float(row.get("overtime") or 0.0),
            "worked_days": int(row.get("worked_days") or 0),
        }

    @api.model
    def lookup_timesheet(self, args):
        yard = (args.get("yard") or "").strip()
        if not yard:
            raise BridgeHttpError(400, "invalid_input", "yard is required.")
        date_from = self._parse_date(args.get("date_from"), "date_from")
        date_to = self._parse_date(args.get("date_to"), "date_to")
        if date_to < date_from:
            raise BridgeHttpError(
                400, "invalid_input", "date_to is before date_from."
            )
        department = self._department(self.env, yard)
        wizard = None
        try:
            wizard = self.env["hr.attendance.timesheet.wizard"].create(
                {
                    "department_id": department.id,
                    "date_from": date_from,
                    "date_to": date_to,
                }
            )
            payload = wizard._prepare_timesheet()
            blocks = []
            for section_id, label in TIMESHEET_SECTIONS:
                rows = payload.get(section_id) or []
                blocks.append(
                    {
                        "id": section_id,
                        "label": label,
                        "rows": [
                            self._serialize_timesheet_row(row) for row in rows
                        ],
                    }
                )
            return {
                "timesheet": {
                    "yard": department.name or yard,
                    "date_from": fields.Date.to_string(date_from),
                    "date_to": fields.Date.to_string(date_to),
                    "dates": [
                        fields.Date.to_string(day) for day in payload.get("dates") or []
                    ],
                    "blocks": blocks,
                }
            }
        except AccessError as exc:
            raise BridgeHttpError(403, "forbidden", str(exc)) from exc
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc
        finally:
            if wizard:
                wizard.sudo().unlink()

    @api.model
    def _close_domain(self, args):
        day = self._parse_date(args.get("date"))
        start, end = self._local_day_bounds(day)
        parts = [("check_in", ">=", start), ("check_in", "<", end)]
        yard = (args.get("yard") or "").strip()
        if yard:
            department = self._department(self.env, yard)
            dept_ids = (
                self.env["hr.department"]
                .sudo()
                .search([("id", "child_of", department.id)])
                .ids
            )
            parts.append(("department_id", "in", dept_ids))
        if (args.get("emp_code") or "").strip() or (args.get("name") or "").strip():
            employees = self._employees(self.env, args)
            if not employees:
                return None
            parts.append(("employee_id", "in", employees.ids))
        return parts

    @api.model
    def lookup_offsystem_closes(self, args):
        domain = self._close_domain(args)
        if domain is None:
            return {"closes": []}
        records = self.env["hr.attendance.offsystem.close"].search(
            domain, limit=200, order="check_in desc, id desc"
        )
        closes = []
        for record in records:
            regular = record.regular_hours or 0.0
            overtime = record.overtime_hours or 0.0
            closes.append(
                {
                    "id": str(record.id),
                    "emp_code": record.employee_id.emp_code or "",
                    "name": record.employee_id.name or "",
                    "employee_name": record.employee_id.name or "",
                    "date": fields.Date.to_string(record.work_date)
                    if record.work_date
                    else "",
                    "yard": record.department_id.name or "",
                    "hours": regular + overtime,
                    "regular_hours": regular,
                    "overtime_hours": overtime,
                    "shift_label": record.shift_label or "",
                    "reason": record.reason or "",
                    "check_in": self._format_dt(record.check_in),
                    "check_out": self._format_dt(record.check_out),
                    "session_state": record.session_state or "",
                }
            )
        return {"closes": closes}

    @api.model
    def lookup_allowances(self, args):
        day = self._parse_date(args.get("date"))
        parts = [("date", "=", day)]
        yard = (args.get("yard") or "").strip()
        if yard:
            department = self._department(self.env, yard)
            dept_ids = (
                self.env["hr.department"]
                .sudo()
                .search([("id", "child_of", department.id)])
                .ids
            )
            parts.append(("department_id", "in", dept_ids))
        if (args.get("emp_code") or "").strip() or (args.get("name") or "").strip():
            employees = self._employees(self.env, args)
            if not employees:
                return {"allowances": []}
            parts.append(("employee_id", "in", employees.ids))
        Allowance = self.env["hr.attendance.daily.allowance"]
        labels = dict(Allowance._fields["allowance_type"].selection)
        records = Allowance.search(parts, limit=500, order="date desc, id desc")
        allowances = []
        for record in records:
            allowances.append(
                {
                    "id": str(record.id),
                    "emp_code": record.employee_id.emp_code or "",
                    "name": record.employee_id.name or "",
                    "employee_name": record.employee_id.name or "",
                    "date": fields.Date.to_string(record.date) if record.date else "",
                    "yard": record.department_id.name or "",
                    "code": record.allowance_type or "",
                    "allowance_type": record.allowance_type or "",
                    "label": labels.get(record.allowance_type, record.allowance_type)
                    or "",
                }
            )
        return {"allowances": allowances}

    # -- proposal helpers -----------------------------------------------
    @api.model
    def _coerce_hours(self, value):
        if isinstance(value, bool) or value is None:
            raise BridgeHttpError(400, "invalid_input", "Invalid hours.")
        if not isinstance(value, (int, float)):
            raise BridgeHttpError(400, "invalid_input", "Hours must be a number.")
        hours = float(value)
        if not math.isfinite(hours):
            raise BridgeHttpError(400, "invalid_input", "Hours must be a finite number.")
        return hours

    @api.model
    def _coerce_bool(self, value, default=False):
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        raise BridgeHttpError(400, "invalid_input", "Invalid boolean value.")

    @api.model
    def _parse_proposal_id(self, value):
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        if isinstance(value, str) and value.strip().isdigit() and int(value.strip()) > 0:
            return int(value.strip())
        raise BridgeHttpError(400, "invalid_input", "Invalid proposal id.")

    @api.model
    def _key_of(self, payload):
        key = payload.get("idempotency_key") if isinstance(payload, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise BridgeHttpError(
                400, "invalid_input", "idempotency_key is required."
            )
        return key.strip()

    @api.model
    def _expire_own(self):
        now = fields.Datetime.now()
        stale = self.env["hr.attendance.bridge.proposal"].search(
            [
                ("user_id", "=", self.env.uid),
                ("state", "=", "pending"),
                ("expires_at", "<", now),
            ]
        )
        if stale:
            stale.sudo().write({"state": "expired"})
        return now

    @api.model
    def _own_proposal(self, proposal_id):
        pid = self._parse_proposal_id(proposal_id)
        proposal = (
            self.env["hr.attendance.bridge.proposal"].browse(pid).exists()
        )
        if not proposal or proposal.user_id.id != self.env.uid:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        return proposal

    # -- proposal endpoints ---------------------------------------------
    @api.model
    def create_proposal(self, payload):
        if not isinstance(payload, dict):
            raise BridgeHttpError(400, "invalid_input", "Body must be a JSON object.")
        action_type = payload.get("action_type")
        if action_type not in ACTION_METHODS:
            raise BridgeHttpError(400, "invalid_input", "Unsupported action_type.")
        method = payload.get("method") or ACTION_METHODS[action_type]
        if method != ACTION_METHODS[action_type]:
            raise BridgeHttpError(400, "invalid_input", "Method does not match action_type.")
        summary = payload.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise BridgeHttpError(400, "invalid_input", "summary is required.")
        summary = summary.strip()
        args = payload.get("arguments")
        if not isinstance(args, dict):
            raise BridgeHttpError(400, "invalid_input", "arguments must be an object.")
        reason = args.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise BridgeHttpError(400, "invalid_input", "A reason is required.")
        reason = reason.strip()
        hours = self._coerce_hours(args.get("hours"))
        rejected = False
        if action_type == "attendance.captain_overtime":
            rejected = self._coerce_bool(args.get("rejected", False))

        attendance = self._resolve_one_attendance(self.env, args)
        try:
            attendance._check_session_visible()
            attendance._check_session_decidable()
            attendance._ensure_session_open()
            if attendance.session_state == "denied":
                raise UserError(self.env._("Ca đã bị từ chối, không thể sửa."))
            attendance._session_actor_role()
            attendance._require_reason(reason)
            if action_type == "attendance.reduce_regular":
                if float_compare(hours, 0.0, precision_digits=4) < 0:
                    raise UserError(self.env._("Giờ công nhận không được âm."))
                rounded = attendance._round_worked_hours(hours)
                case = attendance.overtime_case_ids[:1]
                if case and case.state == "closed":
                    raise UserError(self.env._("Ca đã đóng, không thể sửa."))
                start, end = attendance._session_bounds()
                if not start:
                    raise UserError(self.env._("Ca thiếu giờ vào."))
                if not end and float_compare(rounded, 0.0, precision_digits=4) <= 0:
                    raise UserError(
                        self.env._(
                            "Giờ công nhận phải lớn hơn 0 để tự chốt giờ ra."
                        )
                    )
                stored_args = {"hours": rounded, "reason": reason}
            else:
                case = attendance.overtime_case_ids[:1]
                if not case:
                    raise UserError(self.env._("Ca không có tăng ca để duyệt."))
                if case.state == "closed":
                    raise UserError(self.env._("Tăng ca đã đóng."))
                if rejected:
                    stored_args = {"hours": 0.0, "reason": reason, "rejected": True}
                else:
                    if float_compare(hours, 0.0, precision_digits=4) < 0:
                        raise UserError(self.env._("Giờ tăng ca không được âm."))
                    cap = case._cap_hours()
                    if float_compare(hours, cap, precision_digits=4) > 0:
                        raise UserError(
                            self.env._(
                                "Giờ duyệt không vượt quá giờ ứng viên hoặc hạn mức."
                            )
                        )
                    stored_args = {"hours": hours, "reason": reason, "rejected": False}
        except AccessError as exc:
            raise BridgeHttpError(403, "forbidden", str(exc)) from exc
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc

        expires = fields.Datetime.now() + timedelta(minutes=PROPOSAL_TTL_MINUTES)
        record = self.env["hr.attendance.bridge.proposal"].create(
            {
                "user_id": self.env.uid,
                "attendance_id": attendance.id,
                "action_type": action_type,
                "method": method,
                "arguments_json": json.dumps(stored_args, ensure_ascii=False),
                "reason": reason,
                "summary_vi": summary,
                "expires_at": expires,
                "task_id": payload.get("task_id") if isinstance(payload.get("task_id"), str) else False,
                "request_id": payload.get("request_id") if isinstance(payload.get("request_id"), str) else False,
            }
        )
        return {
            "id": str(record.id),
            "action_type": record.action_type,
            "summary": record.summary_vi,
            "status": record.state,
            "expires_at": record.expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    @api.model
    def claim_proposal(self, proposal_id, payload):
        pid = self._parse_proposal_id(proposal_id)
        key = self._key_of(payload)
        method = payload.get("method") if isinstance(payload, dict) else None
        now = self._expire_own()
        self.env.cr.execute(
            """
            SELECT state, claim_key, expires_at, method
              FROM hr_attendance_bridge_proposal
             WHERE id = %s AND user_id = %s
             FOR UPDATE
            """,
            (pid, self.env.uid),
        )
        row = self.env.cr.fetchone()
        if not row:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        state, claim_key, expires_at, method_name = row
        if method and method != method_name:
            raise BridgeHttpError(400, "invalid_input", "Method does not match proposal.")
        if state == "expired":
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending" and expires_at < now:
            self.env.cr.execute(
                "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                (pid,),
            )
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "processing" and claim_key == key:
            return {"status": "processing", "method": method_name}
        if state != "pending":
            raise BridgeHttpError(
                400, "invalid_input", "Proposal is no longer pending."
            )
        self.env.cr.execute(
            """
            UPDATE hr_attendance_bridge_proposal
               SET state = 'processing', claim_key = %s
             WHERE id = %s AND user_id = %s AND state = 'pending'
            """,
            (key, pid, self.env.uid),
        )
        return {"status": "processing", "method": method_name}

    @api.model
    def execute_proposal(self, proposal_id, payload):
        pid = self._parse_proposal_id(proposal_id)
        key = self._key_of(payload)
        method = payload.get("method") if isinstance(payload, dict) else None
        now = self._expire_own()
        self.env.cr.execute(
            """
            SELECT state, claim_key, execute_key, expires_at, action_type, method
              FROM hr_attendance_bridge_proposal
             WHERE id = %s AND user_id = %s
             FOR UPDATE
            """,
            (pid, self.env.uid),
        )
        row = self.env.cr.fetchone()
        if not row:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        (
            state,
            claim_key,
            execute_key,
            expires_at,
            action_type,
            method_name,
        ) = row
        if method and method != method_name:
            raise BridgeHttpError(400, "invalid_input", "Method does not match proposal.")
        if state == "confirmed":
            if execute_key == key:
                return {"status": "confirmed", "method": method_name}
            raise BridgeHttpError(
                400, "invalid_input", "Proposal has already been confirmed."
            )
        if state == "expired":
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending":
            if expires_at < now:
                self.env.cr.execute(
                    "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                    (pid,),
                )
                raise BridgeHttpError(409, "expired", "Proposal has expired.")
            raise BridgeHttpError(
                400, "invalid_input", "Proposal has not been claimed."
            )
        if state != "processing":
            raise BridgeHttpError(
                400, "invalid_input", "Proposal is no longer processing."
            )
        if expires_at < now:
            self.env.cr.execute(
                "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                (pid,),
            )
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if claim_key and claim_key != key:
            raise BridgeHttpError(
                400, "invalid_input", "idempotency_key does not match the claim."
            )

        proposal = self.env["hr.attendance.bridge.proposal"].browse(pid).exists()
        if not proposal:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        try:
            with self.env.cr.savepoint():
                args = proposal.get_arguments()
                if not isinstance(args, dict):
                    raise UserError(self.env._("Invalid proposal arguments."))
                reason = (args.get("reason") or "").strip()
                hours = self._coerce_hours(args.get("hours"))
                attendance = proposal.attendance_id
                if action_type == "attendance.reduce_regular":
                    attendance.action_reduce_regular(hours, reason)
                elif action_type == "attendance.captain_overtime":
                    rejected = self._coerce_bool(
                        args.get("rejected", False), default=False
                    )
                    attendance.action_captain_overtime(
                        hours, reason, rejected=rejected
                    )
                else:
                    raise UserError(self.env._("Unsupported action."))
        except AccessError as exc:
            proposal.sudo().write(
                {
                    "state": "pending",
                    "claim_key": False,
                    "error_message": str(exc),
                }
            )
            raise BridgeHttpError(403, "forbidden", str(exc)) from exc
        except (UserError, ValidationError, ValueError, TypeError, KeyError) as exc:
            proposal.sudo().write(
                {
                    "state": "pending",
                    "claim_key": False,
                    "error_message": str(exc),
                }
            )
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc

        proposal.sudo().write(
            {
                "state": "confirmed",
                "confirmed_at": fields.Datetime.now(),
                "execute_key": key,
                "error_message": False,
            }
        )
        return {"status": "confirmed", "method": method_name}

    @api.model
    def dismiss_proposal(self, proposal_id, payload):
        pid = self._parse_proposal_id(proposal_id)
        now = self._expire_own()
        self.env.cr.execute(
            """
            SELECT state, expires_at
              FROM hr_attendance_bridge_proposal
             WHERE id = %s AND user_id = %s
             FOR UPDATE
            """,
            (pid, self.env.uid),
        )
        row = self.env.cr.fetchone()
        if not row:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        state, expires_at = row
        if state == "expired":
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending" and expires_at < now:
            self.env.cr.execute(
                "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                (pid,),
            )
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state != "pending":
            raise BridgeHttpError(
                400, "invalid_input", "Proposal is no longer pending."
            )
        self.env.cr.execute(
            "UPDATE hr_attendance_bridge_proposal SET state = 'dismissed' WHERE id = %s",
            (pid,),
        )
        return {"status": "dismissed"}
