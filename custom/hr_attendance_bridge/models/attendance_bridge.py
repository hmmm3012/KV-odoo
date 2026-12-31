# -*- coding: utf-8 -*-

import base64
import hashlib
import hmac
import json
import math
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta

import pytz
from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import float_compare

from odoo.addons.hr_attendance_offsystem.models.offsystem_close import (
    EVIDENCE_ATTACHMENT_DESCRIPTION,
)

PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
ICP_JWT_SECRET = "hr_attendance_bridge.jwt_secret"
# Platform admin directory lookup. Its own aud + scope keep these tokens and the
# per-user delegation tokens (aud odoo-agent) from ever standing in for each other.
PLATFORM_TOKEN_ISSUER = "platform"
PLATFORM_TOKEN_AUDIENCE = "odoo-bridge"
USER_LOOKUP_SCOPE = "odoo.users.lookup"
PLATFORM_TOKEN_MAX_TTL_SECONDS = 65  # 60 s plus clock skew
USER_LOOKUP_DEFAULT_LIMIT = 20
USER_LOOKUP_MAX_LIMIT = 50
USER_LOOKUP_MAX_QUERY = 100
MAX_USER_LOOKUP_BODY_BYTES = 4 * 1024
YARD_QUEUE_MAX_LIMIT = 200  # odoo-agent reads the rest with offset
WORKING_WINDOW_HOURS = 24
PROPOSAL_TTL_MINUTES = 30
MAX_PROPOSAL_BODY_BYTES = 21 * 1024 * 1024
MAX_EVIDENCE_IMAGES = 3
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024
EVIDENCE_NOTE_MAX_LENGTH = 2000
EVIDENCE_MIME_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
EVIDENCE_ITEM_FIELDS = {"file_name", "mime_type", "content_base64"}

ACTION_METHODS = {
    "attendance.set_recognized_hours": "action_set_recognized_hours",
    "attendance.captain_overtime": "action_captain_overtime",
    "attendance.hr_overtime": "action_hr_overtime",
    "attendance.deny": "action_deny_session",
    "attendance.undo_deny": "action_undo_deny_session",
    "attendance.restore": "action_restore_session",
    "attendance.confirm_checkout": "action_confirm_checkout",
    "attendance.correct_boundary": "hr.attendance.correction.submit_for",
    "attendance.offsystem_close": "hr.attendance.offsystem.close.create",
    "attendance.allowance_set": "hr.attendance.daily.allowance.set",
    "kpi.score_set": "action_save",
    "kpi.lock": "action_hr_lock",
    "contract.assign_number": "action_kv_assign_contract_number",
    "contract.remove": "action_kv_remove_contract",
}

# Deprecated names kept for older clients and stored proposals.
LEGACY_ACTION_ALIASES = {
    "attendance.reduce_regular": "attendance.set_recognized_hours",
}
LEGACY_METHOD_ALIASES = {
    "action_reduce_regular": "action_set_recognized_hours",
}

SESSION_ACTIONS = {
    "attendance.set_recognized_hours",
    "attendance.captain_overtime",
    "attendance.hr_overtime",
    "attendance.deny",
    "attendance.undo_deny",
    "attendance.restore",
    "attendance.confirm_checkout",
    "attendance.correct_boundary",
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
    def __init__(self, status, code, message, extra=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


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
    def _verified_payload(self, raw):
        """Payload of an unexpired HS256 token signed with our secret, or None.

        Callers must still check aud and the claims they rely on.
        """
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
        return payload

    @api.model
    def verify_token(self, raw):
        payload = self._verified_payload(raw)
        if payload is None or payload.get("aud") != "odoo-agent":
            return None
        exp = payload["exp"]
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            return None
        uid = payload.get("odoo_uid")
        if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
            return None
        return {"sub": sub, "aud": "odoo-agent", "exp": exp, "odoo_uid": uid}

    @api.model
    def _verify_platform_token(self, raw, scope):
        """True for a short-lived token Platform signed for itself with `scope`.

        It names no Odoo user, so it is accepted only by routes that ask for it.
        """
        payload = self._verified_payload(raw)
        return bool(
            payload is not None
            and payload.get("iss") == PLATFORM_TOKEN_ISSUER
            and payload.get("aud") == PLATFORM_TOKEN_AUDIENCE
            and payload.get("scope") == scope
            and payload["exp"] <= time.time() + PLATFORM_TOKEN_MAX_TTL_SECONDS
        )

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
    def _parse_month(self, value, label="month"):
        if not isinstance(value, str) or not value.strip():
            raise BridgeHttpError(400, "invalid_input", f"{label} must be YYYY-MM.")
        text = value.strip()
        if re.match(r"^\d{4}-\d{2}$", text):
            text = text + "-01"
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", text):
            raise BridgeHttpError(400, "invalid_input", f"{label} must be YYYY-MM.")
        try:
            day = datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError:
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be YYYY-MM."
            ) from None
        return day.replace(day=1)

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
    def _department_attendance_domain(self, env, department):
        dept_ids = (
            env["hr.department"].sudo().search([("id", "child_of", department.id)]).ids
        )
        locations = env["hr.department"].sudo().browse(dept_ids).mapped(
            "attendance_location_id"
        )
        # An office shared by several departments does not say whose shift it is.
        shared = (
            env["hr.department"]
            .sudo()
            .search(
                [
                    ("attendance_location_id", "in", locations.ids),
                    ("id", "not in", dept_ids),
                ]
            )
            .attendance_location_id
        )
        location_ids = (locations - shared).ids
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
    def _edit_block_details(self, attendance):
        if attendance.session_state == "closed":
            return "closed", "Ca đã đóng."
        if attendance.session_state == "denied":
            return "denied", "Ca đã bị từ chối."
        return self._decide_block_details(attendance)

    @api.model
    def _decide_block_details(self, attendance):
        """Why this user may not decide the shift, as (code, message)."""
        if attendance.can_decide_session:
            return "", ""
        user = self.env.user
        is_hr = user.has_group("hr_attendance.group_hr_attendance_officer")
        is_captain = user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
        if not is_hr and not is_captain:
            return "no_permission", "Bạn không có quyền sửa ca này."
        if not attendance._user_owns_validating_lot():
            return "other_yard", "Ca thuộc bãi khác, bạn không có quyền sửa."
        if not attendance._captain_edit_window_open():
            company = attendance.employee_id.company_id or self.env.company
            days = max(0, company.attendance_captain_edit_days or 0)
            return (
                "outside_edit_window",
                f"Đã quá hạn sửa (chỉ sửa được trong {days} ngày). "
                "Ca này cần nhân sự xử lý.",
            )
        return "no_permission", "Bạn không có quyền sửa ca này."

    @api.model
    def _edit_block_reason(self, attendance):
        return self._edit_block_details(attendance)[1]

    @api.model
    def _edit_block_code(self, attendance):
        return self._edit_block_details(attendance)[0]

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
            "edit_block_code": self._edit_block_code(attendance),
            "edit_block_reason": self._edit_block_reason(attendance),
            "can_decide_session": bool(attendance.can_decide_session),
            "can_review_overtime": bool(attendance.can_review_overtime),
        }

    @api.model
    def _shift_bounds(self, attendance):
        """Start and end as stored now, for comparing a shift with itself later."""
        start = attendance.effective_check_in or attendance.check_in
        end = attendance.effective_check_out or attendance.check_out
        return [
            fields.Datetime.to_string(start) if start else "",
            fields.Datetime.to_string(end) if end else "",
        ]

    @api.model
    def _shift_label(self, attendance):
        def clock(value):
            return pytz.UTC.localize(value).astimezone(PORTAL_TZ)

        start = clock(attendance.effective_check_in or attendance.check_in)
        end = attendance.effective_check_out or attendance.check_out
        if not end:
            return f"{start:%H:%M %d/%m} – chưa có giờ ra"
        end = clock(end)
        if end.date() == start.date():
            return f"{start:%H:%M}–{end:%H:%M} {start:%d/%m}"
        return f"{start:%H:%M %d/%m} – {end:%H:%M %d/%m}"

    @api.model
    def _shift_clock_matches(self, value, moments, label):
        """value is HH:MM or YYYY-MM-DD HH:MM in Vietnam time."""
        text = str(value).strip().replace("T", " ")
        if not re.match(r"^(\d{4}-\d{2}-\d{2} )?\d{1,2}:\d{2}$", text):
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be HH:MM or YYYY-MM-DD HH:MM."
            )
        day, _sep, clock = text.rpartition(" ")
        clock = clock.zfill(5)
        for moment in moments:
            if not moment:
                continue
            local = pytz.UTC.localize(moment).astimezone(PORTAL_TZ)
            if local.strftime("%H:%M") == clock and (
                not day or local.strftime("%Y-%m-%d") == day
            ):
                return True
        return False

    @api.model
    def _pick_shifts(self, records, args):
        """Keep the shifts the caller described by id, start or end."""
        for key in ("shift_start", "shift_end"):
            if args.get(key):
                self._shift_clock_matches(args[key], (), key)  # format check
        raw_id = args.get("attendance_id")
        if raw_id not in (None, "", False):
            if isinstance(raw_id, bool) or not re.match(r"^[0-9]{1,18}$", str(raw_id).strip()):
                raise BridgeHttpError(400, "invalid_input", "Invalid attendance_id.")
            wanted = int(str(raw_id).strip())
            records = records.filtered(lambda record: record.id == wanted)
        if args.get("shift_start"):
            records = records.filtered(
                lambda record: self._shift_clock_matches(
                    args["shift_start"],
                    (record.effective_check_in, record.check_in),
                    "shift_start",
                )
            )
        if args.get("shift_end"):
            records = records.filtered(
                lambda record: self._shift_clock_matches(
                    args["shift_end"],
                    (record.effective_check_out, record.check_out),
                    "shift_end",
                )
            )
        return records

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
        department = self._department(env, args.get("yard"), employees if len(employees) == 1 else None)
        domain = self._attendance_domain(
            env, day, employees, department, args.get("queue")
        )
        candidates = env["hr.attendance"].search(
            domain, limit=25, order="check_in, id"
        )
        if not candidates:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy ca chấm công.")
        records = self._pick_shifts(candidates, args)
        if len(records) == 1:
            return records
        people = candidates.employee_id
        options = [
            f"{record.employee_id.name}: {self._shift_label(record)}"
            if len(people) > 1
            else self._shift_label(record)
            for record in (records or candidates)
        ]
        if not records:
            raise BridgeHttpError(
                400,
                "shift_not_found",
                "Không có ca khớp giờ đã nêu. Các ca trong ngày: "
                f"{'; '.join(options)}.",
                {"options": options},
            )
        raise BridgeHttpError(
            400,
            "shift_ambiguous",
            f"Có nhiều ca khớp: {'; '.join(options)}. Cần chọn đúng một ca theo giờ vào, giờ ra.",
            {"options": options},
        )

    # -- read endpoints -------------------------------------------------
    @api.model
    def whoami_profile(self):
        """Trimmed profile of the delegated user.

        Computed on the with_user env from the Bearer token. Officers are not
        given a yard list. Job title is read with sudo only after the linked
        employee is resolved, because Odoo 19 stores job_id on hr.version and
        a site captain cannot read that record directly.
        """
        user = self.env.user
        name, emp_code, job = self._whoami_identity(user)
        login, email = self._whoami_contact(user)
        is_officer = user.has_group(
            "hr_attendance.group_hr_attendance_officer"
        ) or user.has_group("base.group_system")
        is_captain = user.has_group(
            "hr_attendance_portal.group_hr_attendance_site_captain"
        )
        roles = []
        if is_captain:
            roles.append("site_captain")
        if is_officer:
            roles.append("hr_officer")
        yards = []
        if is_captain and not is_officer:
            yards = self._whoami_yard_names(user)
        return {
            "odoo_uid": user.id,
            "name": name,
            "emp_code": emp_code,
            "job": job,
            "login": login,
            "email": email,
            "roles": roles,
            "yards": yards,
            "yards_unrestricted": bool(is_officer),
            "can_read_contracts": self._can_read_contracts(),
            "can_read_kpi": self._can_read_kpi(),
        }

    @api.model
    def _can_read_contracts(self):
        user = self.env.user
        checker = getattr(user, "_kv_has_hr_contract_manager_access", None)
        if checker:
            return bool(checker())
        return user.has_group("hr.group_hr_manager")

    @api.model
    def _can_read_kpi(self):
        user = self.env.user
        return (
            user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
            or user.has_group("hr_attendance.group_hr_attendance_officer")
            or user.has_group("base.group_system")
        )

    @api.model
    def _require_contract_access(self):
        if not self._can_read_contracts():
            raise BridgeHttpError(
                403, "forbidden", "Bạn không có quyền xem hợp đồng."
            )

    @api.model
    def _require_kpi_access(self):
        if not self._can_read_kpi():
            raise BridgeHttpError(403, "forbidden", "Bạn không có quyền xem KPI.")

    @api.model
    def _whoami_employee(self, user):
        employee = self.env["hr.employee"].browse()
        if "employee_id" in user._fields:
            try:
                employee = user.employee_id
            except AccessError:
                employee = self.env["hr.employee"].browse()
        if not employee:
            employee = self.env["hr.employee"].search(
                [("user_id", "=", user.id)], limit=1
            )
        return employee

    @api.model
    def _whoami_identity(self, user):
        employee = self._whoami_employee(user)
        if not employee:
            return user.name or "", "", ""
        try:
            job = employee.job_id
            job_name = (job.name or "") if job else ""
            return employee.name or "", employee.emp_code or "", job_name
        except AccessError:
            # Own employee only. job_id lives on hr.version, which a captain
            # cannot read; do not search any other employee.
            safe = employee.sudo()
            job = safe.job_id
            job_name = (job.name or "") if job else ""
            return safe.name or "", safe.emp_code or "", job_name

    @api.model
    def _whoami_contact(self, user):
        """Login and email of the token user, best effort.

        Additive identity fields so the Platform admin console can label an
        Odoo identity with a human name/email instead of only the raw uid.
        Both fields are self-readable on res.users; a missing or unreadable
        field degrades to an empty string and is never logged.
        """

        def read(field_name):
            if field_name not in user._fields:
                return ""
            try:
                return user[field_name] or ""
            except (AccessError, KeyError):
                return ""

        return read("login"), read("email")

    @api.model
    def _whoami_yard_names(self, user):
        department_ids = user._hr_site_captain_department_ids()
        if not department_ids:
            return []
        departments = self.env["hr.department"].browse(department_ids)
        try:
            names = []
            for department in departments:
                if department.exists():
                    names.append(department.name or "")
            return names
        except AccessError:
            visible = departments.sudo().exists()
            return [department.name or "" for department in visible]

    @api.model
    def _fold_text(self, value):
        """Lowercase without Vietnamese accents, so "nguyen" finds "Nguyễn"."""
        text = unicodedata.normalize("NFD", str(value or "").lower())
        text = "".join(char for char in text if not unicodedata.combining(char))
        return " ".join(text.replace("đ", "d").split())

    @api.model
    def _lookup_platform_users(self, payload):
        """Active internal users for the Platform admin console.

        {"q": text, "limit": n} searches name, login and email; {"odoo_uid": n}
        reads one user. The route has checked the Platform token. Only the
        identifying fields below leave Odoo. Portal/public users, archived users
        and OdooBot are never returned, so they cannot be linked.

        Keep the leading underscore: this reads with sudo, and a public method
        would let any logged-in user call it over RPC.
        """
        unknown = set(payload) - {"q", "limit", "odoo_uid"}
        if unknown:
            raise BridgeHttpError(
                400, "invalid_input", f"{sorted(unknown)[0]} is not allowed."
            )
        domain = [
            ("active", "=", True),
            ("share", "=", False),
            ("id", "!=", SUPERUSER_ID),
        ]
        words = []
        limit = USER_LOOKUP_DEFAULT_LIMIT
        if "odoo_uid" in payload:
            if len(payload) > 1:
                raise BridgeHttpError(
                    400, "invalid_input", "odoo_uid cannot be combined with q or limit."
                )
            uid = payload["odoo_uid"]
            if isinstance(uid, bool) or not isinstance(uid, int) or not 0 < uid < 2**31:
                raise BridgeHttpError(
                    400, "invalid_input", "odoo_uid must be a positive integer."
                )
            domain.append(("id", "=", uid))
        else:
            query = payload.get("q", "")
            if not isinstance(query, str) or len(query) > USER_LOOKUP_MAX_QUERY:
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"q must be text of at most {USER_LOOKUP_MAX_QUERY} characters.",
                )
            words = self._fold_text(query).split()
            limit = payload.get("limit", USER_LOOKUP_DEFAULT_LIMIT)
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= USER_LOOKUP_MAX_LIMIT
            ):
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"limit must be between 1 and {USER_LOOKUP_MAX_LIMIT}.",
                )
        # Matched here rather than with ilike: the database has no unaccent, and
        # most names carry accents. The internal user list is small.
        rows = [
            {
                "odoo_uid": user.id,
                "name": user.name or "",
                "login": user.login or "",
                "email": user.email or "",
            }
            for user in self.env["res.users"].sudo().search(domain, order="name, id")
        ]
        if words:
            rows = [
                row
                for row in rows
                if all(
                    word in self._fold_text(f"{row['name']} {row['login']} {row['email']}")
                    for word in words
                )
            ]
        return {"users": rows[:limit], "has_more": len(rows) > limit}

    @api.model
    def lookup_employees(self, args):
        emp_code = (args.get("emp_code") or "").strip()
        name = (args.get("name") or "").strip()
        if not emp_code and not name:
            raise BridgeHttpError(
                400, "invalid_input", "emp_code or name is required."
            )
        if self._flag(args, "include_former"):
            return self._lookup_employees_with_former(args)
        employees = self._employees(self.env, args)
        rows = []
        for employee in employees[:50]:
            department = employee.sudo().department_id
            job = employee.sudo().job_id
            rows.append(
                {
                    "name": employee.name or "",
                    "emp_code": employee.emp_code or "",
                    "department": department.name if department else "",
                    "job": job.name if job else "",
                }
            )
        return {"employees": rows}

    @api.model
    def lookup_kpi_sheet(self, args):
        self._require_kpi_access()
        yard = self._text_of(args, "yard", "yard")
        month = self._parse_month(args.get("month"), "month")
        department = self._department(self.env, yard)
        sheet = self.env["hr.kpi.monthly.sheet"].search(
            [
                ("department_id", "=", department.id),
                ("month_date", "=", month),
            ],
            limit=1,
        )
        if not sheet:
            raise BridgeHttpError(
                404, "not_found", "Không tìm thấy bảng KPI tháng."
            )
        employees = []
        for line in sheet.employee_ids:
            employee = line.employee_id
            employees.append(
                {
                    "monthly_employee_id": str(line.id),
                    "name": employee.name or "",
                    "emp_code": employee.emp_code or "",
                    "total_deduction_percent": line.total_deduction_percent or 0.0,
                    "kpi_remaining_percent": line.kpi_remaining_percent or 0.0,
                    "has_deduction": bool(line.has_deduction),
                }
            )
        daily_lines = []
        for line in self.env["hr.kpi.daily.line"].search(
            [("sheet_id", "=", sheet.id)], order="date, id", limit=5000
        ):
            employee = line.employee_id
            criterion = line.criterion_id
            daily_lines.append(
                {
                    "monthly_employee_id": str(line.monthly_employee_id.id),
                    "name": employee.name or "",
                    "emp_code": employee.emp_code or "",
                    "date": fields.Date.to_string(line.date) if line.date else "",
                    "criterion": criterion.name if criterion else "",
                    "criterion_code": criterion.code if criterion else "",
                    "group_code": line.group_code or "",
                    "is_fail": bool(line.is_fail),
                    "deduction_percent": line.deduction_percent or 0.0,
                    "note": line.note or "",
                }
            )
        return {
            "sheet": {
                "id": str(sheet.id),
                "state": sheet.state or "",
                "month": fields.Date.to_string(sheet.month_date),
                "department": department.name or "",
                "lock_deadline": fields.Date.to_string(sheet.lock_deadline)
                if sheet.lock_deadline
                else "",
            },
            "employees": employees,
            "daily_lines": daily_lines,
        }

    @api.model
    def _serialize_contract(self, version):
        employee = version.employee_id
        contract_type = version.contract_type_id
        department = employee.sudo().department_id
        return {
            "version_id": str(version.id),
            "employee_id": employee.id,
            "name": employee.name or "",
            "emp_code": employee.emp_code or "",
            "department": department.name if department else "",
            "contract_number": version.name or "",
            "start": fields.Date.to_string(version.contract_date_start)
            if version.contract_date_start
            else "",
            "end": fields.Date.to_string(version.contract_date_end)
            if version.contract_date_end
            else "",
            "type": (contract_type.name or contract_type.display_name)
            if contract_type
            else "",
        }

    @api.model
    def lookup_contracts(self, args):
        self._require_contract_access()
        emp_code = (args.get("emp_code") or "").strip()
        name = (args.get("name") or "").strip()
        if not emp_code and not name:
            raise BridgeHttpError(
                400, "invalid_input", "emp_code or name is required."
            )
        employees = self._employees(self.env, args)
        if not employees:
            return {"contracts": []}
        yard = (args.get("yard") or "").strip()
        if yard:
            department = self._department(self.env, yard)
            dept_ids = (
                self.env["hr.department"]
                .sudo()
                .search([("id", "child_of", department.id)])
                .ids
            )
            employees = employees.filtered(
                lambda employee: employee.sudo().department_id.id in dept_ids
            )
            if not employees:
                return {"contracts": []}
        versions = self.env["hr.version"].search(
            [("employee_id", "in", employees.ids)],
            order="contract_date_start desc, id desc",
            limit=200,
        )
        contracts = []
        for version in versions:
            if not version.contract_date_start and not (version.name or "").startswith(
                "HD."
            ):
                continue
            contracts.append(self._serialize_contract(version))
        return {"contracts": contracts}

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
    def _yard_queue_filter(self, value):
        name = (value or "needs_action").strip() or "needs_action"
        allowed = {"needs_action", "missing_checkout", "overtime_pending", "working", "all"}
        if name not in allowed:
            raise BridgeHttpError(
                400,
                "invalid_input",
                "filter must be needs_action, missing_checkout, overtime_pending, working, or all.",
            )
        return name

    @api.model
    def _yard_queue_limit(self, value):
        if value in (None, ""):
            return 25
        try:
            limit = int(value)
        except (TypeError, ValueError):
            raise BridgeHttpError(400, "invalid_input", "limit must be an integer.") from None
        if limit < 1:
            raise BridgeHttpError(400, "invalid_input", "limit must be at least 1.")
        return min(limit, YARD_QUEUE_MAX_LIMIT)

    @api.model
    def _yard_queue_offset(self, value):
        if value in (None, ""):
            return 0
        try:
            offset = int(value)
        except (TypeError, ValueError):
            raise BridgeHttpError(400, "invalid_input", "offset must be an integer.") from None
        if offset < 0:
            raise BridgeHttpError(400, "invalid_input", "offset must be 0 or more.")
        return offset

    @api.model
    def _default_yard_name(self, env, yard):
        if yard and str(yard).strip():
            return str(yard).strip()
        names = self._whoami_yard_names(env.user)
        if len(names) == 1:
            return names[0]
        raise BridgeHttpError(
            400, "invalid_input", "yard is required when the user has more than one yard."
        )

    @api.model
    def _yard_queue_domain(self, filter_name, base_domain):
        """An open shift is a missing check-out once it passes the company's limit.

        The hourly job stores that as exception_code, and the web list "Ca cần xử
        lý" reads it. Here the same rule is applied at the time of the question,
        so a shift does not wait for the next run of the job.
        """
        if filter_name == "all":
            return []
        if filter_name == "overtime_pending":
            return [("overtime_state", "=", "pending_captain")]
        if filter_name == "working":
            # The same rule as work_status "at_work", which is not stored.
            return [
                ("check_out", "=", False),
                ("effective_check_out", "=", False),
                ("session_state", "!=", "denied"),
            ]
        Attendance = self.env["hr.attendance"].sudo()
        now = fields.Datetime.now()
        # sudo only to read each shift's company; the queue is searched as the user.
        watched = Attendance.search(
            expression.AND([base_domain, Attendance._checkout_watch_domain()])
        )
        overdue = watched.filtered(lambda shift: shift._checkout_overdue(now))
        stored = [("exception_code", "=", "missing_checkout")]
        if filter_name == "needs_action":
            stored = [
                "|",
                "|",
                ("session_state", "in", ["pending_review", "modification_pending"]),
                ("overtime_state", "=", "pending_captain"),
            ] + stored
        return expression.OR(
            [
                [("id", "in", overdue.ids)],
                expression.AND(
                    [
                        [
                            ("id", "not in", watched.ids),
                            ("session_state", "not in", ["denied", "closed"]),
                        ],
                        stored,
                    ]
                ),
            ]
        )

    @api.model
    def _yard_queue_previous_day(self, args, filter_name):
        value = str(args.get("include_previous_day") or "0").strip()
        if value not in ("0", "1"):
            raise BridgeHttpError(
                400, "invalid_input", "include_previous_day must be 1 or 0."
            )
        if value == "1" and filter_name not in (
            "needs_action",
            "missing_checkout",
            "overtime_pending",
        ):
            raise BridgeHttpError(
                400,
                "invalid_input",
                "include_previous_day needs filter needs_action, missing_checkout "
                "or overtime_pending.",
            )
        return value == "1"

    @api.model
    def _yard_queue_base_domain(self, day, department, filter_name):
        now = fields.Datetime.now()
        if filter_name != "working" or day != self.env["hr.attendance"]._local_day(now):
            return self._attendance_domain(self.env, day, None, department, None)
        # Who is at work now includes a night shift that started yesterday. An
        # older open punch is a forgotten check-out, not somebody at work.
        return expression.AND(
            [
                [("check_in", ">=", now - timedelta(hours=WORKING_WINDOW_HOURS))],
                self._department_attendance_domain(self.env, department),
            ]
        )

    @api.model
    def _serialize_yard_queue_row(self, env, attendance):
        row = self._serialize_attendance(env, attendance)
        shift = attendance.sudo()
        code = shift.exception_code or ""
        if shift.filtered_domain(shift._checkout_watch_domain()):
            code = "missing_checkout" if shift._checkout_overdue(fields.Datetime.now()) else "none"
        row["exception_code"] = code
        row["missing_checkout"] = code == "missing_checkout" and shift.session_state not in (
            "denied",
            "closed",
        )
        return row

    @api.model
    def lookup_yard_queue(self, args):
        day = self._parse_date(args.get("date"))
        yard = self._default_yard_name(self.env, args.get("yard"))
        department = self._department(self.env, yard)
        if not department:
            raise BridgeHttpError(400, "invalid_input", "yard is required.")
        filter_name = self._yard_queue_filter(args.get("filter"))
        limit = self._yard_queue_limit(args.get("limit"))
        offset = self._yard_queue_offset(args.get("offset"))
        previous_day = self._yard_queue_previous_day(args, filter_name)
        base_domain = self._yard_queue_base_domain(day, department, filter_name)
        if previous_day:
            before = self._attendance_domain(
                self.env, day - timedelta(days=1), None, department, None
            )
            base_domain = expression.OR([before, base_domain])
        domain = expression.AND(
            [base_domain, self._yard_queue_domain(filter_name, base_domain)]
        )
        records = self.env["hr.attendance"].search(
            domain, limit=limit + 1, offset=offset, order="check_in desc, id desc"
        )
        truncated = len(records) > limit
        records = records[:limit]
        return {
            "yard": department.sudo().name or yard,
            "unit": self._unit_payload(self.env, department, yard),
            "date": fields.Date.to_string(day),
            "filter": filter_name,
            "include_previous_day": previous_day,
            "truncated": truncated,
            "offset": offset,
            "next_offset": offset + limit if truncated else None,
            "shifts": [
                self._serialize_yard_queue_row(self.env, record) for record in records
            ],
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
    def _serialize_timesheet(self, department, yard, date_from, date_to, payload):
        blocks = []
        for section_id, label in TIMESHEET_SECTIONS:
            rows = payload.get(section_id) or []
            blocks.append(
                {
                    "id": section_id,
                    "label": label,
                    "rows": [self._serialize_timesheet_row(row) for row in rows],
                }
            )
        return {
            "yard": department.name or yard,
            "date_from": fields.Date.to_string(date_from),
            "date_to": fields.Date.to_string(date_to),
            "dates": [
                fields.Date.to_string(day) for day in payload.get("dates") or []
            ],
            "blocks": blocks,
        }

    @api.model
    def _timesheet_request(self, args):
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
        return yard, date_from, date_to, department

    @api.model
    def lookup_timesheet(self, args):
        yard, date_from, date_to, department = self._timesheet_request(args)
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
            return {
                "timesheet": self._serialize_timesheet(
                    department, yard, date_from, date_to, payload
                ),
                "unit": self._unit_payload(self.env, department, yard),
            }
        except AccessError as exc:
            raise BridgeHttpError(403, "forbidden", str(exc)) from exc
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc
        finally:
            if wizard:
                wizard.sudo().unlink()

    @api.model
    def export_timesheet(self, args):
        """Run the same export as the web button "Xuất bảng công" under env.user.

        The wizard's action_export() and _render_xlsx() are the exact code the
        button and /hr_attendance_portal/timesheet/<id> call, so permissions,
        date limits, workbook contents and formatting stay identical.
        """
        yard, date_from, date_to, department = self._timesheet_request(args)
        wizard = None
        try:
            # The request has no session, so without this the file has US dates.
            wizard = self.env["hr.attendance.timesheet.wizard"].with_context(
                lang=self.env.user.lang
            ).create(
                {
                    "department_id": department.id,
                    "date_from": date_from,
                    "date_to": date_to,
                }
            )
            wizard.action_export()
            content = wizard._render_xlsx()
            file_name = wizard._filename()
            payload = wizard._prepare_timesheet()
            return {
                "file": {
                    "file_name": file_name,
                    "mime_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content_base64": base64.b64encode(content).decode("ascii"),
                    "size": len(content),
                },
                "timesheet": self._serialize_timesheet(
                    department, yard, date_from, date_to, payload
                ),
                "unit": self._unit_payload(self.env, department, yard),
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
                    "evidence_note": record.evidence_note or "",
                    "attachment_count": len(record.attachment_ids),
                    "attachment_names": sorted(record.attachment_ids.mapped("name")),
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
    def _coerce_number(self, value, label="number"):
        if (
            isinstance(value, bool)
            or value is None
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be a finite number."
            )
        return float(value)

    @api.model
    def _resolve_kpi_criterion(self, env, value):
        if isinstance(value, bool) or value is None:
            raise BridgeHttpError(400, "invalid_input", "criterion is required.")
        text = str(value).strip()
        if not text:
            raise BridgeHttpError(400, "invalid_input", "criterion is required.")
        Criterion = env["hr.kpi.criterion"]
        base = Criterion._daily_criteria_domain()
        criterion = Criterion.search(base + [("code", "=ilike", text)], limit=1)
        if not criterion:
            criterion = Criterion.search(base + [("name", "ilike", text)], limit=1)
        if not criterion and text.isdigit():
            criterion = Criterion.search(base + [("id", "=", int(text))], limit=1)
        if not criterion:
            raise BridgeHttpError(
                400, "invalid_input", "Không tìm thấy tiêu chí KPI."
            )
        return criterion

    @api.model
    def _resolve_contract_version(self, env, args, employee):
        version_id = args.get("version_id")
        if version_id not in (None, "", False):
            if isinstance(version_id, bool):
                raise BridgeHttpError(400, "invalid_input", "Invalid version_id.")
            try:
                vid = int(version_id)
            except (TypeError, ValueError):
                raise BridgeHttpError(
                    400, "invalid_input", "Invalid version_id."
                ) from None
            if vid <= 0:
                raise BridgeHttpError(400, "invalid_input", "Invalid version_id.")
            version = env["hr.version"].browse(vid).exists()
            if not version or version.employee_id.id != employee.id:
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    "Không tìm thấy phiên bản hợp đồng của nhân viên.",
                )
            return version
        version = employee.version_id
        if not version:
            raise BridgeHttpError(
                400, "invalid_input", "Nhân viên chưa có phiên bản hợp đồng."
            )
        return version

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
    def _validate_evidence(self, evidence, action_type):
        if evidence is None:
            return []
        if action_type != "attendance.offsystem_close":
            raise BridgeHttpError(
                400,
                "invalid_input",
                "evidence is only supported for attendance.offsystem_close.",
            )
        if not isinstance(evidence, list):
            raise BridgeHttpError(
                400, "invalid_input", "evidence must be a list of 1 to 3 images."
            )
        if not 1 <= len(evidence) <= MAX_EVIDENCE_IMAGES:
            raise BridgeHttpError(
                400, "invalid_input", "evidence must contain 1 to 3 images."
            )
        items = []
        for index, item in enumerate(evidence):
            label = f"evidence[{index}]"
            if not isinstance(item, dict):
                raise BridgeHttpError(
                    400, "invalid_input", f"{label} must be an object."
                )
            unknown = sorted(set(item) - EVIDENCE_ITEM_FIELDS)
            if unknown:
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"{label} has unsupported field(s): {', '.join(unknown)}.",
                )
            file_name = item.get("file_name")
            if file_name is not None:
                if not isinstance(file_name, str) or not file_name.strip():
                    raise BridgeHttpError(
                        400, "invalid_input", f"{label}.file_name must be a non-empty string."
                    )
                file_name = file_name.strip()
                if (
                    len(file_name) > 255
                    or file_name in (".", "..")
                    or re.search(r"[/\\\x00-\x1f\x7f]", file_name)
                ):
                    raise BridgeHttpError(
                        400, "invalid_input", f"{label}.file_name is not safe."
                    )
            mime_type = item.get("mime_type")
            if not isinstance(mime_type, str):
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"{label}.mime_type must be image/jpeg, image/png or image/webp.",
                )
            mime_type = mime_type.strip().lower()
            if mime_type not in EVIDENCE_MIME_TYPES:
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"{label}.mime_type must be image/jpeg, image/png or image/webp.",
                )
            content = item.get("content_base64")
            if not isinstance(content, str) or not content:
                raise BridgeHttpError(
                    400, "invalid_input", f"{label}.content_base64 is required."
                )
            try:
                raw = base64.b64decode(content.encode("ascii"), validate=True)
            except Exception:
                raise BridgeHttpError(
                    400, "invalid_input", f"{label}.content_base64 is not valid base64."
                ) from None
            if not raw:
                raise BridgeHttpError(
                    400, "invalid_input", f"{label} image is empty."
                )
            if len(raw) > MAX_EVIDENCE_BYTES:
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"{label} image exceeds the 5 MB limit.",
                )
            if not self._matches_evidence_mime(raw, mime_type):
                raise BridgeHttpError(
                    400,
                    "invalid_input",
                    f"{label} content does not match mime_type {mime_type}.",
                )
            items.append({
                "mime_type": mime_type,
                "raw": raw,
                "extension": EVIDENCE_MIME_TYPES[mime_type],
            })
        return items

    @api.model
    def _matches_evidence_mime(self, raw, mime_type):
        if mime_type == "image/jpeg":
            return raw.startswith(b"\xff\xd8\xff")
        if mime_type == "image/png":
            return raw.startswith(b"\x89PNG\r\n\x1a\n")
        if mime_type == "image/webp":
            return (
                len(raw) >= 12
                and raw[:4] == b"RIFF"
                and raw[8:12] == b"WEBP"
            )
        return False

    @api.model
    def _create_proposal_evidence(self, proposal, evidence_items):
        Attachment = self.env["ir.attachment"]
        for index, item in enumerate(evidence_items, start=1):
            Attachment.create({
                "name": f"evidence-{index}.{item['extension']}",
                "description": EVIDENCE_ATTACHMENT_DESCRIPTION,
                "type": "binary",
                "datas": base64.b64encode(item["raw"]),
                "mimetype": item["mime_type"],
                "res_model": proposal._name,
                "res_id": proposal.id,
                "public": False,
            })

    @api.model
    def _proposal_evidence_attachments(self, proposal_ids):
        ids = [proposal_ids] if isinstance(proposal_ids, int) else list(proposal_ids)
        if not ids:
            return self.env["ir.attachment"]
        return self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "hr.attendance.bridge.proposal"),
            ("res_id", "in", ids),
            ("res_field", "=", False),
        ])

    @api.model
    def _delete_proposal_evidence(self, proposal_ids):
        attachments = self._proposal_evidence_attachments(proposal_ids)
        if attachments:
            attachments.sudo().unlink()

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
            self._delete_proposal_evidence(stale.ids)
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

    @api.model
    def _text_of(self, args, key, label=None, required=True):
        value = args.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if required:
                raise BridgeHttpError(
                    400, "invalid_input", f"{label or key} is required."
                )
            return ""
        if not isinstance(value, str):
            raise BridgeHttpError(
                400, "invalid_input", f"{label or key} must be a string."
            )
        return value.strip()

    @api.model
    def _parse_datetime(self, value, label="datetime"):
        if not isinstance(value, str) or not value.strip():
            raise BridgeHttpError(400, "invalid_input", f"{label} is required.")
        text = value.strip().replace("Z", "+00:00")
        if not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text):
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be an ISO datetime."
            )
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise BridgeHttpError(
                400, "invalid_input", f"{label} must be an ISO datetime."
            ) from None
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(pytz.UTC).replace(tzinfo=None)
        return parsed

    @api.model
    def _resolve_employee(self, env, args):
        if not (args.get("emp_code") or "").strip() and not (args.get("name") or "").strip():
            raise BridgeHttpError(
                400, "invalid_input", "emp_code or name is required."
            )
        employees = self._employees(env, args)
        if not employees:
            raise BridgeHttpError(400, "invalid_input", "Không tìm thấy nhân viên.")
        if len(employees) > 1:
            raise BridgeHttpError(
                400, "invalid_input", "Có nhiều nhân viên khớp; cần mã hoặc tên rõ hơn."
            )
        return employees

    @api.model
    def _canonical_action_type(self, action_type):
        if not isinstance(action_type, str):
            return ""
        return LEGACY_ACTION_ALIASES.get(action_type, action_type)

    @api.model
    def _canonical_method(self, method):
        if not isinstance(method, str):
            return ""
        return LEGACY_METHOD_ALIASES.get(method, method)

    # -- proposal endpoints ---------------------------------------------
    @api.model
    def _prepare_stored_write(self, action_type, args, summary=""):
        attendance = False
        stored_args = {}
        proposal_reason = ""
        if action_type in {"contract.assign_number", "contract.remove"}:
            self._require_contract_access()
        if action_type in {"kpi.score_set", "kpi.lock"}:
            self._require_kpi_access()
        if action_type in SESSION_ACTIONS:
            attendance = self._resolve_one_attendance(self.env, args)
            attendance._check_session_visible()
            attendance._ensure_session_open()
            role = attendance._session_actor_role()
            if action_type == "attendance.set_recognized_hours":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                if attendance.session_state == "denied":
                    raise UserError(self.env._("Ca đã bị từ chối, không thể sửa."))
                hours = self._coerce_hours(args.get("hours"))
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
                        self.env._("Giờ công nhận phải lớn hơn 0 để tự chốt giờ ra.")
                    )
                stored_args = {"hours": rounded, "reason": reason}
                proposal_reason = reason
            elif action_type == "attendance.captain_overtime":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                if attendance.session_state == "denied":
                    raise UserError(self.env._("Ca đã bị từ chối, không thể sửa."))
                hours = self._coerce_hours(args.get("hours"))
                rejected = self._coerce_bool(args.get("rejected", False))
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
                            self.env._("Giờ duyệt không vượt quá giờ ứng viên hoặc hạn mức.")
                        )
                    stored_args = {"hours": hours, "reason": reason, "rejected": False}
                proposal_reason = reason
            elif action_type == "attendance.hr_overtime":
                if role != "hr":
                    raise AccessError(self.env._("Only HR can review overtime."))
                note = self._text_of(args, "note", "note")
                attendance._require_reason(note)
                hours = self._coerce_hours(args.get("hours"))
                discrepancy = self._coerce_bool(args.get("discrepancy", False))
                if not attendance.overtime_case_ids[:1]:
                    raise UserError(self.env._("Ca không có tăng ca để duyệt."))
                stored_args = {
                    "hours": hours,
                    "note": note,
                    "discrepancy": discrepancy,
                }
                proposal_reason = note
            elif action_type == "attendance.deny":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                stored_args = {"reason": reason}
                proposal_reason = reason
            elif action_type == "attendance.undo_deny":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                if attendance.session_state != "denied":
                    raise UserError(self.env._("Only a denied session can be undone."))
                hours = self._coerce_hours(args.get("hours"))
                stored_args = {"hours": hours, "reason": reason}
                proposal_reason = reason
            elif action_type == "attendance.restore":
                if role != "hr":
                    raise AccessError(self.env._("Only HR can restore a denied session."))
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                hours = self._coerce_hours(args.get("hours"))
                stored_args = {"hours": hours, "reason": reason}
                proposal_reason = reason
            elif action_type == "attendance.confirm_checkout":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                check_out = self._parse_datetime(args.get("check_out"), "check_out")
                stored_args = {
                    "check_out": fields.Datetime.to_string(check_out),
                    "reason": reason,
                }
                proposal_reason = reason
            elif action_type == "attendance.correct_boundary":
                reason = self._text_of(args, "reason")
                attendance._require_reason(reason)
                attendance._check_session_decidable()
                correction_type = self._text_of(args, "correction_type")
                if correction_type not in ("check_in", "check_out"):
                    raise UserError(
                        self.env._("Choose a check-in or check-out correction.")
                    )
                proposed = self._parse_datetime(args.get("proposed"), "proposed")
                stored_args = {
                    "correction_type": correction_type,
                    "proposed": fields.Datetime.to_string(proposed),
                    "reason": reason,
                }
                proposal_reason = reason
        elif action_type in {
            "attendance.offsystem_close",
            "attendance.allowance_set",
        }:
            employee = self._resolve_employee(self.env, args)
            yard = self._text_of(args, "yard", "yard")
            department = self._department(self.env, yard, employee, for_write=True)
            if not department:
                raise UserError(self.env._("yard is required."))
            if action_type == "attendance.offsystem_close":
                reason = self._text_of(args, "reason")
                check_in = self._parse_datetime(args.get("check_in"), "check_in")
                check_out = self._parse_datetime(args.get("check_out"), "check_out")
                now = fields.Datetime.now()
                if check_out <= check_in:
                    raise UserError(self.env._("Giờ ra phải sau giờ vào."))
                if check_in > now or check_out > now:
                    raise UserError(
                        self.env._("Không được chọn thời gian trong tương lai.")
                    )
                evidence_note = args.get("evidence_note")
                if evidence_note is None:
                    evidence_note = ""
                elif not isinstance(evidence_note, str):
                    raise UserError(
                        self.env._("evidence_note must be a string.")
                    )
                else:
                    evidence_note = evidence_note.strip()
                    if len(evidence_note) > EVIDENCE_NOTE_MAX_LENGTH:
                        raise UserError(
                            self.env._(
                                "evidence_note is too long (max %(max)s characters).",
                                max=EVIDENCE_NOTE_MAX_LENGTH,
                            )
                        )
                stored_args = {
                    "employee_id": employee.id,
                    "department_id": department.id,
                    "check_in": fields.Datetime.to_string(check_in),
                    "check_out": fields.Datetime.to_string(check_out),
                    "reason": reason,
                }
                if evidence_note:
                    stored_args["evidence_note"] = evidence_note
                proposal_reason = reason
            else:
                day = self._parse_date(args.get("date"))
                allowance_type = self._text_of(args, "allowance_type")
                allowed = dict(
                    self.env["hr.attendance.daily.allowance"]
                    ._fields["allowance_type"]
                    .selection
                )
                if allowance_type not in allowed:
                    raise UserError(self.env._("Chọn một loại phụ cấp."))
                stored_args = {
                    "employee_id": employee.id,
                    "department_id": department.id,
                    "date": fields.Date.to_string(day),
                    "allowance_type": allowance_type,
                }
                proposal_reason = summary
        elif action_type == "kpi.score_set":
            employee = self._resolve_employee(self.env, args)
            day = self._parse_date(args.get("date"))
            yard = (args.get("yard") or "").strip()
            if yard:
                department = self._department(self.env, yard, employee, for_write=True)
            else:
                department = employee.sudo().department_id
                if not department:
                    raise UserError(self.env._("Nhân viên chưa có bãi xe."))
                department.sudo().with_user(self.env.user).check_access("read")
            month = day.replace(day=1)
            sheet = self.env["hr.kpi.monthly.sheet"].search(
                [
                    ("department_id", "=", department.id),
                    ("month_date", "=", month),
                ],
                limit=1,
            )
            if not sheet:
                raise UserError(
                    self.env._("Chưa có bảng KPI tháng cho bãi này.")
                )
            if sheet.state != "draft":
                raise UserError(self.env._("Bảng KPI tháng đã chốt."))
            criterion = self._resolve_kpi_criterion(
                self.env, args.get("criterion")
            )
            note = args.get("note")
            if note is not None and not isinstance(note, str):
                raise UserError(self.env._("note must be a string."))
            note = (note or "").strip()
            deduction_percent = 0.0
            if args.get("deduction_percent") is not None:
                deduction_percent = self._coerce_number(
                    args.get("deduction_percent"), "deduction_percent"
                )
            if criterion.group_code in ("A", "B"):
                if deduction_percent <= 0:
                    raise UserError(
                        self.env._(
                            "Nhóm A/B: nhập % bị trừ (lớn hơn 0) trước khi lưu."
                        )
                    )
                if (
                    criterion.cap_percent
                    and deduction_percent > criterion.cap_percent
                ):
                    raise UserError(
                        self.env._("Bị trừ vượt trần cho tiêu chí này.")
                    )
            stored_args = {
                "sheet_id": sheet.id,
                "employee_id": employee.id,
                "date": fields.Date.to_string(day),
                "criterion_id": criterion.id,
                "note": note,
                "deduction_percent": deduction_percent,
            }
            proposal_reason = note or summary
        elif action_type == "kpi.lock":
            yard = self._text_of(args, "yard", "yard")
            department = self._department(self.env, yard)
            month = self._parse_month(args.get("month"), "month")
            sheet = self.env["hr.kpi.monthly.sheet"].search(
                [
                    ("department_id", "=", department.id),
                    ("month_date", "=", month),
                ],
                limit=1,
            )
            if not sheet:
                raise UserError(
                    self.env._("Chưa có bảng KPI tháng cho bãi này.")
                )
            if sheet.state != "draft":
                raise UserError(self.env._("Bảng KPI tháng đã chốt."))
            stored_args = {"sheet_id": sheet.id}
            proposal_reason = summary
        elif action_type in {
            "contract.assign_number",
            "contract.remove",
        }:
            employee = self._resolve_employee(self.env, args)
            yard = (args.get("yard") or "").strip()
            if yard:
                department = self._department(self.env, yard, employee, for_write=True)
                dept_ids = (
                    self.env["hr.department"]
                    .sudo()
                    .search([("id", "child_of", department.id)])
                    .ids
                )
                if employee.sudo().department_id.id not in dept_ids:
                    raise UserError(
                        self.env._("Nhân viên không thuộc bãi xe đã chọn.")
                    )
            version = self._resolve_contract_version(
                self.env, args, employee
            )
            stored_args = {
                "employee_id": employee.id,
                "version_id": version.id,
            }
            proposal_reason = summary
        if attendance:
            stored_args["expected_shift"] = self._shift_bounds(attendance)
        return attendance, stored_args, proposal_reason

    @api.model
    def _check_same_shift(self, attendance, args):
        """The shift confirmed must still be the one the user was shown."""
        expected = args.get("expected_shift")
        # Searched, not browsed, so the user's record rules apply again.
        current = self.env["hr.attendance"].search([("id", "=", attendance.id)])
        if not current:
            raise AccessError(self.env._("Bạn không còn quyền với ca này."))
        if not expected or self._shift_bounds(current) != expected:
            raise UserError(
                self.env._(
                    "Giờ của ca đã thay đổi sau khi lập đề xuất. "
                    "Hãy xem lại ca và gửi yêu cầu mới."
                )
            )

    @api.model
    def create_proposal(self, payload):
        if not isinstance(payload, dict):
            raise BridgeHttpError(400, "invalid_input", "Body must be a JSON object.")
        action_type = self._canonical_action_type(payload.get("action_type"))
        expected_method = ACTION_METHODS.get(action_type)
        if not expected_method:
            raise BridgeHttpError(400, "invalid_input", "Unsupported action_type.")
        requested_method = payload.get("method") or expected_method
        method = self._canonical_method(requested_method)
        if method != expected_method:
            raise BridgeHttpError(400, "invalid_input", "Method does not match action_type.")
        summary = payload.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise BridgeHttpError(400, "invalid_input", "summary is required.")
        summary = summary.strip()
        args = payload.get("arguments")
        if not isinstance(args, dict):
            raise BridgeHttpError(400, "invalid_input", "arguments must be an object.")
        if "attachment_ids" in payload or "attachments" in payload:
            raise BridgeHttpError(
                400,
                "invalid_input",
                "Client attachment IDs are not accepted; send image bytes via evidence.",
            )
        raw_items = args.get("items")
        argument_maps = [args] + (
            [item for item in raw_items if isinstance(item, dict)]
            if isinstance(raw_items, list)
            else []
        )
        if any(
            "attachment_ids" in item or "attachments" in item or "evidence" in item
            for item in argument_maps
        ):
            raise BridgeHttpError(
                400,
                "invalid_input",
                "Pass evidence only as top-level evidence, not inside arguments.",
            )
        evidence_items = self._validate_evidence(payload.get("evidence"), action_type)
        if evidence_items and isinstance(raw_items, list):
            raise BridgeHttpError(
                400,
                "invalid_input",
                "evidence is only supported for a single attendance.offsystem_close proposal, not a batch.",
            )
        try:
            batch_items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
            if len(batch_items) > 1:
                stored_items = []
                attendance = False
                reasons = []
                for item in batch_items:
                    one_attendance, one_stored, one_reason = self._prepare_stored_write(action_type, item, summary)
                    if one_attendance and not attendance:
                        attendance = one_attendance
                    employee_name = (item.get("name") or "").strip()
                    if not employee_name and one_attendance:
                        employee_name = one_attendance.sudo().employee_id.name or ""
                    stored_items.append({
                        **one_stored,
                        "attendance_id": one_attendance.id if one_attendance else False,
                        "name": employee_name,
                        "emp_code": (item.get("emp_code") or "").strip(),
                    })
                    if one_reason:
                        reasons.append(one_reason)
                stored_args = {"items": stored_items}
                proposal_reason = "; ".join(reasons) or summary
            else:
                source = batch_items[0] if len(batch_items) == 1 else args
                attendance, stored_args, proposal_reason = self._prepare_stored_write(action_type, source, summary)
        except AccessError as exc:
            raise BridgeHttpError(403, "forbidden", str(exc)) from exc
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc

        if evidence_items:
            stored_args["evidence_count"] = len(evidence_items)
        expires = fields.Datetime.now() + timedelta(minutes=PROPOSAL_TTL_MINUTES)
        try:
            with self.env.cr.savepoint():
                record = self.env["hr.attendance.bridge.proposal"].sudo().create(
                    {
                        "user_id": self.env.uid,
                        "attendance_id": attendance.id if attendance else False,
                        "action_type": action_type,
                        "method": method,
                        "arguments_json": json.dumps(stored_args, ensure_ascii=False),
                        "reason": proposal_reason,
                        "summary_vi": summary,
                        "expires_at": expires,
                        "task_id": payload.get("task_id") if isinstance(payload.get("task_id"), str) else False,
                        "request_id": payload.get("request_id") if isinstance(payload.get("request_id"), str) else False,
                    }
                )
                if evidence_items:
                    self._create_proposal_evidence(record, evidence_items)
        except (BridgeHttpError, AccessError):
            raise
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            raise BridgeHttpError(400, "invalid_input", str(exc)) from exc
        return {
            "id": str(record.id),
            "action_type": record.action_type,
            "summary": record.summary_vi,
            "status": record.state,
            "shift": self._shift_label(attendance)
            if attendance and "items" not in stored_args
            else "",
            "expires_at": record.expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "evidence_count": len(evidence_items),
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
        method_name = self._canonical_method(method_name)
        if method and self._canonical_method(method) != method_name:
            raise BridgeHttpError(400, "invalid_input", "Method does not match proposal.")
        if state == "expired":
            self._delete_proposal_evidence(pid)
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending" and expires_at < now:
            self.env.cr.execute(
                "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                (pid,),
            )
            self._delete_proposal_evidence(pid)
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
    def _apply_stored_write(self, action_type, args, attendance, proposal=None):
        if not isinstance(args, dict):
            raise UserError(self.env._("Invalid proposal arguments."))
        reason = (args.get("reason") or "").strip()
        hours = None
        if action_type in {
            "attendance.set_recognized_hours",
            "attendance.captain_overtime",
            "attendance.hr_overtime",
            "attendance.undo_deny",
            "attendance.restore",
        }:
            hours = self._coerce_hours(args.get("hours"))
        if action_type in SESSION_ACTIONS and not attendance:
            raise UserError(self.env._("Invalid proposal target."))
        if action_type in SESSION_ACTIONS:
            self._check_same_shift(attendance, args)
        if action_type == "attendance.set_recognized_hours":
            attendance.action_set_recognized_hours(hours, reason)
        elif action_type == "attendance.captain_overtime":
            rejected = self._coerce_bool(
                args.get("rejected", False), default=False
            )
            attendance.action_captain_overtime(
                hours, reason, rejected=rejected
            )
        elif action_type == "attendance.hr_overtime":
            attendance.action_hr_overtime(
                hours,
                args.get("note") or "",
                discrepancy=self._coerce_bool(
                    args.get("discrepancy", False), default=False
                ),
            )
        elif action_type == "attendance.deny":
            attendance.action_deny_session(reason)
        elif action_type == "attendance.undo_deny":
            attendance.action_undo_deny_session(hours, reason)
        elif action_type == "attendance.restore":
            attendance.action_restore_session(hours, reason)
        elif action_type == "attendance.confirm_checkout":
            check_out = self._parse_datetime(args.get("check_out"), "check_out")
            attendance.action_confirm_checkout(check_out, reason)
        elif action_type == "attendance.correct_boundary":
            correction_type = args.get("correction_type")
            proposed = self._parse_datetime(args.get("proposed"), "proposed")
            attendance.action_request_correction(correction_type, proposed, reason)
        elif action_type == "attendance.offsystem_close":
            employee = self.env["hr.employee"].browse(
                int(args.get("employee_id") or 0)
            ).exists()
            department = self.env["hr.department"].browse(
                int(args.get("department_id") or 0)
            ).exists()
            if not employee or not department:
                raise UserError(self.env._("Invalid off-system close target."))
            check_in = self._parse_datetime(args.get("check_in"), "check_in")
            check_out = self._parse_datetime(args.get("check_out"), "check_out")
            evidence_note = args.get("evidence_note")
            if evidence_note is not None and not isinstance(evidence_note, str):
                raise UserError(self.env._("Invalid evidence_note."))
            close_vals = {
                "employee_id": employee.id,
                "department_id": department.id,
                "check_in": check_in,
                "check_out": check_out,
                "reason": reason,
            }
            if evidence_note and evidence_note.strip():
                close_vals["evidence_note"] = evidence_note.strip()
            if proposal:
                attachment_ids = proposal._evidence_attachments().ids
                if attachment_ids:
                    close_vals["attachment_ids"] = [(6, 0, attachment_ids)]
            self.env["hr.attendance.offsystem.close"].with_context(
                tz="Asia/Ho_Chi_Minh"
            ).create(close_vals)
        elif action_type == "attendance.allowance_set":
            employee = self.env["hr.employee"].browse(
                int(args.get("employee_id") or 0)
            ).exists()
            department = self.env["hr.department"].browse(
                int(args.get("department_id") or 0)
            ).exists()
            if not employee or not department:
                raise UserError(self.env._("Invalid allowance target."))
            day = self._parse_date(args.get("date"))
            allowance_type = args.get("allowance_type")
            Allowance = self.env["hr.attendance.daily.allowance"]
            existing = Allowance.search(
                [
                    ("employee_id", "=", employee.id),
                    ("department_id", "=", department.id),
                    ("date", "=", day),
                ],
                limit=1,
            )
            if existing:
                if existing.allowance_type != allowance_type:
                    existing.write({"allowance_type": allowance_type})
            else:
                Allowance.create(
                    {
                        "employee_id": employee.id,
                        "department_id": department.id,
                        "date": day,
                        "allowance_type": allowance_type,
                    }
                )
        elif action_type == "kpi.score_set":
            sheet = self.env["hr.kpi.monthly.sheet"].browse(
                int(args.get("sheet_id") or 0)
            ).exists()
            employee = self.env["hr.employee"].browse(
                int(args.get("employee_id") or 0)
            ).exists()
            criterion = self.env["hr.kpi.criterion"].browse(
                int(args.get("criterion_id") or 0)
            ).exists()
            if not sheet or not employee or not criterion:
                raise UserError(self.env._("Invalid KPI target."))
            if sheet.state != "draft":
                raise UserError(self.env._("Bảng KPI tháng đã chốt."))
            day = self._parse_date(args.get("date"))
            entry = self.env["hr.kpi.daily.entry"].create(
                {
                    "sheet_id": sheet.id,
                    "employee_id": employee.id,
                    "date": day,
                    "criterion_id": criterion.id,
                    "note": args.get("note") or "",
                    "deduction_percent": self._coerce_number(
                        args.get("deduction_percent", 0.0),
                        "deduction_percent",
                    ),
                }
            )
            entry.action_save()
        elif action_type == "kpi.lock":
            sheet = self.env["hr.kpi.monthly.sheet"].browse(
                int(args.get("sheet_id") or 0)
            ).exists()
            if not sheet:
                raise UserError(self.env._("Invalid KPI target."))
            if sheet.state != "draft":
                raise UserError(self.env._("Bảng KPI tháng đã chốt."))
            sheet.action_hr_lock()
        elif action_type in {
            "contract.assign_number",
            "contract.remove",
        }:
            employee = self.env["hr.employee"].browse(
                int(args.get("employee_id") or 0)
            ).exists()
            version = self.env["hr.version"].browse(
                int(args.get("version_id") or 0)
            ).exists()
            if not version or (
                employee and version.employee_id.id != employee.id
            ):
                raise UserError(
                    self.env._("Invalid contract version target.")
                )
            if action_type == "contract.assign_number":
                version.action_kv_assign_contract_number()
            else:
                version.action_kv_remove_contract()
        else:
            raise UserError(self.env._("Unsupported action."))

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
        action_type = self._canonical_action_type(action_type)
        method_name = self._canonical_method(method_name)
        if method and self._canonical_method(method) != method_name:
            raise BridgeHttpError(400, "invalid_input", "Method does not match proposal.")
        if state == "confirmed":
            if execute_key == key:
                return {"status": "confirmed", "method": method_name}
            raise BridgeHttpError(
                400, "invalid_input", "Proposal has already been confirmed."
            )
        if state == "expired":
            self._delete_proposal_evidence(pid)
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending":
            if expires_at < now:
                self.env.cr.execute(
                    "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                    (pid,),
                )
                self._delete_proposal_evidence(pid)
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
            self._delete_proposal_evidence(pid)
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if claim_key and claim_key != key:
            raise BridgeHttpError(
                400, "invalid_input", "idempotency_key does not match the claim."
            )

        proposal = self.env["hr.attendance.bridge.proposal"].browse(pid).exists()
        if not proposal:
            raise BridgeHttpError(400, "invalid_input", "Unknown proposal.")
        batch_results = None
        try:
            args = proposal.get_arguments()
            if not isinstance(args, dict):
                raise UserError(self.env._("Invalid proposal arguments."))
            items = args.get("items")
            if isinstance(items, list) and items:
                batch_results = []
                any_ok = False
                last_error = None
                for item in items:
                    if not isinstance(item, dict):
                        batch_results.append({
                            "name": "Nhân viên",
                            "ok": False,
                            "message": "Invalid proposal arguments.",
                        })
                        continue
                    name = (item.get("name") or item.get("emp_code") or "Nhân viên")
                    attendance = False
                    if action_type in SESSION_ACTIONS:
                        attendance = self.env["hr.attendance"].browse(
                            int(item.get("attendance_id") or 0)
                        ).exists()
                    try:
                        with self.env.cr.savepoint():
                            self._apply_stored_write(action_type, item, attendance)
                        batch_results.append({"name": name, "ok": True, "message": ""})
                        any_ok = True
                    except AccessError as exc:
                        last_error = exc
                        batch_results.append({"name": name, "ok": False, "message": str(exc)})
                    except (UserError, ValidationError, ValueError, TypeError, KeyError) as exc:
                        last_error = exc
                        batch_results.append({"name": name, "ok": False, "message": str(exc)})
                if not any_ok:
                    if isinstance(last_error, AccessError):
                        raise last_error
                    raise UserError(
                        str(last_error) if last_error else self.env._("Không ghi được ca nào.")
                    )
            else:
                with self.env.cr.savepoint():
                    attendance = proposal.attendance_id if action_type in SESSION_ACTIONS else False
                    if action_type in SESSION_ACTIONS and not attendance:
                        raise UserError(self.env._("Invalid proposal target."))
                    self._apply_stored_write(action_type, args, attendance, proposal=proposal)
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
        payload_out = {"status": "confirmed", "method": method_name}
        if batch_results is not None:
            payload_out["results"] = batch_results
        return payload_out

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
            self._delete_proposal_evidence(pid)
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state == "pending" and expires_at < now:
            self.env.cr.execute(
                "UPDATE hr_attendance_bridge_proposal SET state = 'expired' WHERE id = %s",
                (pid,),
            )
            self._delete_proposal_evidence(pid)
            raise BridgeHttpError(409, "expired", "Proposal has expired.")
        if state != "pending":
            raise BridgeHttpError(
                400, "invalid_input", "Proposal is no longer pending."
            )
        self.env.cr.execute(
            "UPDATE hr_attendance_bridge_proposal SET state = 'dismissed' WHERE id = %s",
            (pid,),
        )
        self._delete_proposal_evidence(pid)
        return {"status": "dismissed"}
