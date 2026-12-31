# -*- coding: utf-8 -*-

from datetime import datetime, timedelta

import pytz

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

from odoo.addons.kv_locale.models.tools import format_user_date

from .attendance_photo_preview import (
    ATTENDANCE_PHOTO_PREVIEW_FIELDS,
    FULL_PHOTO_GROUPS_SPEC,
    PREVIEW_PHOTO_GROUPS_SPEC,
    captain_photo_preview,
)

# Same zone as the attendance portal sheet. Split shifts share one local day.
PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")

# Fields that are noise for a department captain's daily attendance work.
CAPTAIN_ATTENDANCE_FORM_HIDDEN_FIELDS = (
    "in_ip_address",
    "in_browser",
    "in_mode",
    "out_ip_address",
    "out_browser",
    "out_mode",
    "in_face_detected",
    "out_face_detected",
    "portal_suspected_script",
    "in_gps_accuracy",
    "out_gps_accuracy",
    "in_latitude",
    "in_longitude",
    "out_latitude",
    "out_longitude",
    "in_location",
    "out_location",
    "in_city",
    "out_city",
    "in_country_name",
    "out_country_name",
    "in_department_id",
    "out_department_id",
    "validating_department_id",
    "validating_department_manual_id",
)
CAPTAIN_ATTENDANCE_FORM_HIDDEN_BUTTONS = (
    "action_in_attendance_maps",
    "action_out_attendance_maps",
)
CAPTAIN_ATTENDANCE_LIST_HIDDEN_FIELDS = (
    "raw_elapsed_hours",
    "portal_review_status",
    "portal_suspected_script",
    "captain_visibility_role",
    "in_mode",
    "out_mode",
    "in_latitude",
    "in_longitude",
    "out_latitude",
    "out_longitude",
    "in_location",
    "out_location",
    "in_city",
    "out_city",
    "in_country_name",
    "out_country_name",
    "create_uid",
    "write_uid",
    "write_date",
    "overtime_hours",
    "validated_overtime_hours",
    "in_department_id",
    "out_department_id",
    "validating_department_id",
    "validating_department_manual_id",
    "in_location_id",
    "out_location_id",
)
CAPTAIN_ATTENDANCE_SEARCH_HIDDEN = (
    "suspected_script",
    "group_suspected_script",
)


class HrAttendance(models.Model):
    _inherit = "hr.attendance"

    def read(self, fields=None, load="_classic_read"):
        if self.env["hr.employee"]._attendance_punch_photo_mode() == "hidden":
            if fields is not None and ATTENDANCE_PHOTO_PREVIEW_FIELDS.intersection(fields):
                raise AccessError(
                    self.env._("You are not allowed to view attendance photos.")
                )
            records = super().read(fields=fields, load=load)
            if fields is None:
                for values in records:
                    for field_name in ATTENDANCE_PHOTO_PREVIEW_FIELDS:
                        values.pop(field_name, None)
            return records
        return super().read(fields=fields, load=load)

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (
            self.env["hr.employee"]._attendance_punch_photo_mode(),
            self.env.user._is_attendance_captain_only(),
        )

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        employee_model = self.env["hr.employee"]
        if view_type in ("form", "list"):
            arch = employee_model._attendance_restrict_punch_photos(
                arch,
                {
                    "in_face_image": "in_face_image_preview",
                    "out_face_image": "out_face_image_preview",
                },
            )
            if view_type == "form":
                arch = employee_model._attendance_hide_captain_fields(
                    arch,
                    hidden_fields=CAPTAIN_ATTENDANCE_FORM_HIDDEN_FIELDS,
                    hidden_buttons=CAPTAIN_ATTENDANCE_FORM_HIDDEN_BUTTONS,
                    remove_chatter=True,
                )
            else:
                arch = employee_model._attendance_hide_captain_fields(
                    arch,
                    hidden_fields=CAPTAIN_ATTENDANCE_LIST_HIDDEN_FIELDS,
                )
        elif view_type == "search":
            arch = employee_model._attendance_hide_captain_search(
                arch, CAPTAIN_ATTENDANCE_SEARCH_HIDDEN
            )
        return arch, view

    def get_view(self, view_id=None, view_type="form", **options):
        result = super().get_view(view_id=view_id, view_type=view_type, **options)
        if view_type in ("form", "list"):
            result["arch"] = self.env["hr.employee"]._attendance_captain_disable_open(result["arch"])
        return result

    in_mode = fields.Selection(
        selection_add=[("personal_web", "Personal Web")],
        ondelete={"personal_web": "set default"},
    )
    out_mode = fields.Selection(
        selection_add=[("personal_web", "Personal Web")],
        ondelete={"personal_web": "set default"},
    )
    in_location_id = fields.Many2one(
        "hr.attendance.location",
        string="Check-in Workplace",
        readonly=True,
        ondelete="set null",
        index=True,
    )
    out_location_id = fields.Many2one(
        "hr.attendance.location",
        string="Check-out Workplace",
        readonly=True,
        ondelete="set null",
        index=True,
    )
    in_department_id = fields.Many2one(
        "hr.department",
        string="Check-in Department",
        readonly=True,
        ondelete="set null",
        index=True,
    )
    out_department_id = fields.Many2one(
        "hr.department",
        string="Check-out Department",
        readonly=True,
        ondelete="set null",
        index=True,
    )
    validating_department_manual_id = fields.Many2one(
        "hr.department",
        string="Validating Department Override",
        copy=False,
        groups="hr_attendance.group_hr_attendance_officer",
        help="When HR reassigns validating lot ownership for a shift.",
    )
    validating_department_id = fields.Many2one(
        "hr.department",
        string="Validating Department",
        compute="_compute_cross_site_fields",
        store=True,
        index=True,
        readonly=True,
    )
    is_cross_site = fields.Boolean(
        string="Cross-Site Shift",
        compute="_compute_cross_site_fields",
        store=True,
        index=True,
        readonly=True,
    )
    captain_visibility_role = fields.Selection(
        [
            ("owner", "Validating Lot"),
            ("mirror", "Mirror (Read Only)"),
            ("hr", "HR"),
            ("none", "None"),
        ],
        compute="_compute_captain_visibility_role",
    )
    in_gps_accuracy = fields.Float(string="Check-in GPS Accuracy (m)", readonly=True)
    out_gps_accuracy = fields.Float(string="Check-out GPS Accuracy (m)", readonly=True)
    in_face_image = fields.Binary(
        string="Check-in Photo",
        attachment=True,
        readonly=True,
        groups=FULL_PHOTO_GROUPS_SPEC,
    )
    in_face_image_preview = fields.Binary(
        string="Check-in Photo Preview",
        compute="_compute_face_image_previews",
        compute_sudo=True,
        attachment=False,
        readonly=True,
        groups=PREVIEW_PHOTO_GROUPS_SPEC,
    )
    in_face_detected = fields.Boolean(string="Check-in Face Detected", readonly=True)
    out_face_image = fields.Binary(
        string="Check-out Photo",
        attachment=True,
        readonly=True,
        groups=FULL_PHOTO_GROUPS_SPEC,
    )
    out_face_image_preview = fields.Binary(
        string="Check-out Photo Preview",
        compute="_compute_face_image_previews",
        compute_sudo=True,
        attachment=False,
        readonly=True,
        groups=PREVIEW_PHOTO_GROUPS_SPEC,
    )
    out_face_detected = fields.Boolean(string="Check-out Face Detected", readonly=True)
    portal_review_status = fields.Selection(
        [
            ("not_required", "Not Required"),
            ("pending", "Pending"),
            ("reviewed", "Reviewed"),
        ],
        default="not_required",
        index=True,
        string="Portal Review",
    )
    portal_event_ids = fields.One2many(
        "hr.attendance.event",
        "attendance_id",
        string="Portal Events",
    )
    portal_event_count = fields.Integer(compute="_compute_portal_event_count")
    portal_suspected_script = fields.Boolean(
        string="Suspected Scripted Punch",
        compute="_compute_portal_suspected_script",
        store=True,
        index=True,
        help="At least one punch in this session looks like a direct API call instead of the attendance portal. Detection only.",
    )

    @api.depends("portal_event_ids.client_channel")
    def _compute_portal_suspected_script(self):
        for attendance in self:
            attendance.portal_suspected_script = any(
                channel == "scripted"
                for channel in attendance.portal_event_ids.mapped("client_channel")
            )

    def _compute_portal_event_count(self):
        counts = {}
        if self.ids:
            grouped = self.env["hr.attendance.event"].sudo()._read_group(
                [("attendance_id", "in", self.ids)],
                ["attendance_id"],
                ["__count"],
            )
            counts = {attendance.id: count for attendance, count in grouped}
        for attendance in self:
            attendance.portal_event_count = counts.get(attendance.id, 0)

    @api.depends("in_face_image", "out_face_image")
    def _compute_face_image_previews(self):
        for attendance in self:
            attendance.in_face_image_preview = captain_photo_preview(
                attendance.sudo().in_face_image
            )
            attendance.out_face_image_preview = captain_photo_preview(
                attendance.sudo().out_face_image
            )

    session_state = fields.Selection(
        [
            ("active", "Active"),
            ("pending_review", "Pending Review"),
            ("validated", "Validated"),
            ("denied", "Denied"),
            ("modification_pending", "Modification Pending"),
            ("corrected", "Corrected"),
            ("closed", "Closed"),
        ],
        string="Session Status",
        default="active",
        index=True,
        copy=False,
    )
    exception_code = fields.Selection(
        [
            ("none", "None"),
            ("missing_checkout", "Missing Checkout"),
            ("excessive_duration", "Excessive Duration"),
        ],
        string="Exception",
        default="none",
        index=True,
        copy=False,
    )
    raw_elapsed_hours = fields.Float(
        string="Raw Elapsed",
        digits=(16, 4),
        readonly=True,
        copy=False,
    )
    standard_hours = fields.Float(
        string="Standard Hours",
        digits=(16, 4),
        readonly=True,
        copy=False,
        help="Snapshot of the daily standard hours when the session was classified.",
    )
    recognized_regular_hours = fields.Float(
        string="Recognized Hours",
        digits=(16, 4),
        readonly=True,
        copy=False,
    )
    effective_check_in = fields.Datetime(
        string="Effective Check-in",
        readonly=True,
        copy=False,
        help="Used for hour calculation only after HR approves a boundary correction.",
    )
    effective_check_out = fields.Datetime(
        string="Effective Check-out",
        readonly=True,
        copy=False,
        help="Used for hour calculation only after HR approves a boundary correction.",
    )
    overtime_candidate_hours = fields.Float(
        string="Overtime Candidate",
        digits=(16, 4),
        readonly=True,
        copy=False,
    )
    overtime_state = fields.Selection(
        [
            ("not_required", "Not Required"),
            ("pending_captain", "Pending Captain"),
            ("pending_hr_review", "Pending HR Review"),
            ("captain_rejected", "Captain Rejected"),
            ("captain_reviewed", "Captain Reviewed"),
            ("hr_discrepancy", "HR Discrepancy"),
            ("closed", "Closed"),
        ],
        string="Overtime Review",
        default="not_required",
        index=True,
        copy=False,
    )
    payroll_regular_hours = fields.Float(
        string="Payroll Regular Hours",
        digits=(16, 4),
        readonly=True,
        copy=False,
    )
    payroll_overtime_hours = fields.Float(
        string="Payroll Overtime Hours",
        digits=(16, 4),
        readonly=True,
        copy=False,
    )
    closed_from_session_state = fields.Char(copy=False)
    closed_from_overtime_state = fields.Char(copy=False)
    resource_calendar_id = fields.Many2one(
        "resource.calendar",
        related="employee_id.resource_calendar_id",
        string="Work Schedule",
        readonly=True,
    )
    hour_decision_ids = fields.One2many(
        "hr.attendance.hour.decision",
        "attendance_id",
        string="Hour Decisions",
    )
    overtime_case_ids = fields.One2many(
        "hr.attendance.overtime.case",
        "attendance_id",
        string="Overtime Cases",
    )
    correction_ids = fields.One2many(
        "hr.attendance.correction",
        "attendance_id",
        string="Time Corrections",
    )
    work_status = fields.Selection(
        [("at_work", "At Work"), ("finished", "Finished")],
        string="Work Status",
        compute="_compute_work_status",
    )
    can_decide_session = fields.Boolean(compute="_compute_session_buttons")
    can_review_overtime = fields.Boolean(compute="_compute_session_buttons")
    can_hr_review = fields.Boolean(compute="_compute_session_buttons")
    can_undo_deny = fields.Boolean(compute="_compute_session_buttons")
    # Search-only gate for "Ca cần xử lý". Not stored: the answer depends on
    # the current user, and a foreign lot name must not be read to decide it.
    captain_owns_validating_lot = fields.Boolean(
        compute="_compute_captain_owns_validating_lot",
        search="_search_captain_owns_validating_lot",
    )
    captain_approved_hours = fields.Float(
        string="Captain Hours",
        compute="_compute_captain_overtime_review",
        digits=(16, 4),
    )
    captain_overtime_reason = fields.Text(
        string="Captain Reason",
        compute="_compute_captain_overtime_review",
    )
    captain_approved_at = fields.Datetime(
        string="Captain Decision At",
        compute="_compute_captain_overtime_review",
    )
    hr_reviewed_at = fields.Datetime(
        string="Captain Reviewed At",
        compute="_compute_captain_overtime_review",
    )
    approved_list_status = fields.Selection(
        [
            ("pending_hr", "Pending HR"),
            ("pending_captain", "Pending Captain"),
            ("captain_reviewed", "Captain Reviewed"),
            ("hr_discrepancy", "HR Discrepancy"),
            ("captain_rejected", "Captain Rejected"),
            ("corrected", "Corrected"),
            ("correction_rejected", "Correction Rejected"),
            ("denied", "Denied"),
            ("closed", "Closed"),
            ("done", "Done"),
        ],
        string="Status",
        compute="_compute_approved_list_status",
    )

    _DERIVED_SESSION_FIELDS = {
        "session_state",
        "exception_code",
        "raw_elapsed_hours",
        "standard_hours",
        "recognized_regular_hours",
        "effective_check_in",
        "effective_check_out",
        "overtime_candidate_hours",
        "overtime_state",
        "payroll_regular_hours",
        "payroll_overtime_hours",
    }

    @api.depends(
        "overtime_case_ids.captain_hours",
        "overtime_case_ids.captain_reason",
        "overtime_case_ids.captain_at",
        "overtime_case_ids.hr_at",
    )
    def _compute_captain_overtime_review(self):
        for attendance in self:
            case = attendance.overtime_case_ids[:1]
            attendance.captain_approved_hours = case.captain_hours or 0.0
            attendance.captain_overtime_reason = case.captain_reason or False
            attendance.captain_approved_at = case.captain_at
            attendance.hr_reviewed_at = case.hr_at

    @api.depends(
        "session_state",
        "overtime_state",
        "correction_ids.state",
    )
    def _compute_approved_list_status(self):
        """Unified status for the Approved list (overtime and corrections)."""
        for attendance in self:
            correction_states = set(attendance.correction_ids.mapped("state"))
            if "pending" in correction_states or attendance.overtime_state == "pending_hr_review":
                attendance.approved_list_status = "pending_hr"
            elif attendance.overtime_state == "pending_captain":
                attendance.approved_list_status = "pending_captain"
            elif attendance.overtime_state in (
                "captain_reviewed",
                "hr_discrepancy",
                "captain_rejected",
                "closed",
            ):
                attendance.approved_list_status = attendance.overtime_state
            elif attendance.session_state == "denied":
                attendance.approved_list_status = "denied"
            elif (
                "approved" in correction_states
                or attendance.session_state == "corrected"
            ):
                attendance.approved_list_status = "corrected"
            elif "rejected" in correction_states:
                attendance.approved_list_status = "correction_rejected"
            elif attendance.session_state == "closed":
                attendance.approved_list_status = "closed"
            else:
                attendance.approved_list_status = "done"

    @api.depends("check_out", "effective_check_out", "session_state")
    def _compute_work_status(self):
        for attendance in self:
            finished = bool(
                attendance.check_out
                or attendance.effective_check_out
                or attendance.session_state == "denied"
            )
            attendance.work_status = "finished" if finished else "at_work"

    @api.model
    def _department_for_location(self, location):
        if not location:
            return self.env["hr.department"]
        return self.env["hr.department"].search(
            [("attendance_location_id", "=", location.id)],
            limit=1,
        )

    def _resolve_punch_department(self, side):
        """Department tied to the check-in or check-out mark on this shift."""
        self.ensure_one()
        if side == "in":
            if self.in_department_id:
                return self.in_department_id
            if self.in_location_id:
                return self._department_for_location(self.in_location_id)
            return self.env["hr.department"]
        if self.out_department_id:
            return self.out_department_id
        if self.out_location_id:
            return self._department_for_location(self.out_location_id)
        return self.env["hr.department"]

    def _auto_validating_department(self):
        """Primary lot for approvals; matches timesheet check-in priority.

        A department flagged ``timesheet_by_employee_department`` keeps its
        employees' hours on that personnel department, including when they
        punch at another parking lot. ``timesheet_home_and_punch`` does not
        move this department: the punch lot stays the approver, and the
        timesheet also lists the hours on the employee's department.
        An HR validating transfer still wins.
        """
        self.ensure_one()
        home = self.employee_id.department_id
        if home and home.timesheet_by_employee_department:
            return home
        department = self._resolve_punch_department("in")
        if department:
            return department
        department = self._resolve_punch_department("out")
        if department:
            return department
        return home

    @api.depends(
        "in_department_id",
        "out_department_id",
        "in_location_id",
        "out_location_id",
        "employee_id",
        "employee_id.department_id",
        "employee_id.department_id.timesheet_by_employee_department",
        "validating_department_manual_id",
    )
    def _compute_cross_site_fields(self):
        for attendance in self:
            validating = (
                attendance.validating_department_manual_id
                or attendance._auto_validating_department()
            )
            attendance.validating_department_id = validating
            in_dept = attendance._resolve_punch_department("in")
            out_dept = attendance._resolve_punch_department("out")
            attendance.is_cross_site = bool(
                in_dept and out_dept and in_dept != out_dept
            )

    def _user_owns_validating_lot(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        if user.has_group("hr_attendance.group_hr_attendance_officer"):
            return True
        if not user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            return False
        validating = self.validating_department_id
        if not validating:
            return True
        return validating.id in user._hr_site_captain_department_ids()

    @api.depends_context("uid", "su")
    @api.depends("validating_department_id")
    def _compute_captain_owns_validating_lot(self):
        for attendance in self:
            attendance.captain_owns_validating_lot = attendance._user_owns_validating_lot()

    def _captain_owned_validating_lot_domain(self):
        """Shifts whose validating lot this user may decide.

        Officers and anyone who is not a captain are not narrowed here.
        A captain is limited to department ids already expanded for them, so
        the search never reads a foreign ``hr.department`` name.
        """
        user = self.env.user
        if not user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            return []
        if user.has_group("hr_attendance.group_hr_attendance_officer"):
            return []
        department_ids = list(user._hr_site_captain_department_ids())
        if not department_ids:
            return [("validating_department_id", "=", False)]
        return [
            "|",
            ("validating_department_id", "=", False),
            ("validating_department_id", "in", department_ids),
        ]

    def _search_captain_owns_validating_lot(self, operator, value):
        # Odoo 19 rewrites ``= True`` to ``in {True}`` before calling search.
        positive = {"=", "in"}
        negative = {"!=", "not in"}
        if operator not in positive | negative:
            return [(0, "=", 1)]
        if operator in ("=", "!="):
            selected = {bool(value)}
        else:
            try:
                selected = {bool(item) for item in value}
            except TypeError:
                selected = {bool(value)}
        if selected == {True, False}:
            return [] if operator in positive else [(0, "=", 1)]
        if not selected:
            return [(0, "=", 1)] if operator in positive else []
        wants_owned = (True in selected) if operator in positive else (False in selected)
        domain = self._captain_owned_validating_lot_domain()
        if wants_owned:
            return domain
        if not domain:
            return [(0, "=", 1)]
        return ["!"] + domain

    def _sessions_captain_can_decide(self):
        """Drop shifts a captain cannot decide so one foreign or old row cannot abort a batch."""
        user = self.env.user
        if not user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            return self
        if user.has_group("hr_attendance.group_hr_attendance_officer"):
            return self
        return self.filtered(lambda attendance: (
            attendance._user_owns_validating_lot(user)
            and attendance._captain_edit_window_open()
        ))

    @api.depends_context("uid", "su")
    @api.depends("validating_department_id")
    def _compute_captain_visibility_role(self):
        user = self.env.user
        is_hr = user.has_group("hr_attendance.group_hr_attendance_officer")
        is_captain = user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
        for attendance in self:
            if is_hr:
                attendance.captain_visibility_role = "hr"
            elif is_captain and attendance._user_owns_validating_lot(user):
                attendance.captain_visibility_role = "owner"
            elif is_captain:
                attendance.captain_visibility_role = "mirror"
            else:
                attendance.captain_visibility_role = "none"

    @api.depends_context("uid", "su")
    @api.depends(
        "session_state",
        "overtime_candidate_hours",
        "overtime_state",
        "validating_department_id",
        "check_in",
        "effective_check_in",
    )
    def _compute_session_buttons(self):
        user = self.env.user
        is_captain = user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")
        is_hr = user.has_group("hr_attendance.group_hr_attendance_officer")
        for attendance in self:
            open_session = attendance.session_state != "closed"
            captain_window_open = attendance._captain_edit_window_open()
            can_decide = is_hr or (
                is_captain
                and captain_window_open
                and attendance._user_owns_validating_lot(user)
            )
            attendance.can_decide_session = open_session and can_decide
            attendance.can_review_overtime = (
                open_session
                and attendance.session_state != "denied"
                and attendance.overtime_state == "pending_captain"
                and bool(attendance.overtime_case_ids)
                and can_decide
            )
            attendance.can_hr_review = (
                is_hr
                and open_session
                and attendance.overtime_state in ("pending_hr_review", "hr_discrepancy", "captain_rejected")
            )
            deny = attendance.hour_decision_ids.filtered(
                lambda d: d.decision_type == "deny_session"
            )[:1]
            attendance.can_undo_deny = (
                attendance.session_state == "denied"
                and open_session
                and (
                    is_hr
                    or (
                        is_captain
                        and captain_window_open
                        and attendance._user_owns_validating_lot(user)
                        and deny
                        and deny.user_id == user
                    )
                )
            )

    def action_open_portal_events(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Attendance Events"),
            "res_model": "hr.attendance.event",
            "view_mode": "list,form",
            "domain": [("attendance_id", "=", self.id)],
            "context": {"default_attendance_id": self.id, "default_employee_id": self.employee_id.id},
        }

    @api.model
    def _session_elapsed(self, start, end):
        if not start or not end or end < start:
            return 0.0
        return (end - start).total_seconds() / 3600.0

    @api.model
    def _round_seconds_to_payroll_hours(self, total_seconds):
        """Snap worked duration to payroll hours with half-hour steps.

        Lấy H = floor(tổng phút / 60), R = phần dư phút trong khối giờ cuối:
        R < 25 → 0; 25 ≤ R < 45 → +30 phút; 45 ≤ R ≤ 59 → +60 phút.

        Take H = floor(total minutes / 60), R = remainder minutes in the last
        hour block: R < 25 → 0; 25 ≤ R < 45 → +30 min; 45 ≤ R ≤ 59 → +60 min.
        """
        if not total_seconds or total_seconds <= 0:
            return 0
        total_seconds = int(total_seconds)
        total_minutes = total_seconds // 60
        whole_hours = total_minutes // 60
        remainder_minutes = total_minutes % 60
        if remainder_minutes < 25:
            rounded_minutes = whole_hours * 60
        elif remainder_minutes < 45:
            rounded_minutes = whole_hours * 60 + 30
        else:
            rounded_minutes = whole_hours * 60 + 60
        return rounded_minutes * 60

    @api.model
    def _round_elapsed_hours(self, start, end):
        if not start or not end or end < start:
            return 0.0
        seconds = self._round_seconds_to_payroll_hours((end - start).total_seconds())
        return seconds / 3600.0

    @api.model
    def _round_worked_hours(self, hours):
        if not hours or hours <= 0:
            return 0.0
        seconds = self._round_seconds_to_payroll_hours(round(hours * 3600.0))
        return seconds / 3600.0

    def _compute_worked_hours(self):
        super()._compute_worked_hours()
        for attendance in self:
            if attendance.worked_hours:
                attendance.worked_hours = attendance._round_worked_hours(attendance.worked_hours)

    def _session_bounds(self):
        self.ensure_one()
        start = self.effective_check_in or self.check_in
        end = self.effective_check_out or self.check_out
        return start, end

    def _session_duration(self):
        self.ensure_one()
        start, end = self._session_bounds()
        return self._round_elapsed_hours(start, end)

    def _max_regular_hours(self):
        """Regular hours cannot exceed the standard day or the elapsed time."""
        self.ensure_one()
        standard = self.standard_hours or 0.0
        duration = self._session_duration()
        if not standard:
            return duration
        return min(standard, duration)

    @api.model
    def _local_day(self, moment):
        """Calendar date of a naive UTC datetime in Asia/Ho_Chi_Minh."""
        if not moment:
            return False
        return pytz.UTC.localize(moment).astimezone(PORTAL_TZ).date()

    @api.model
    def _captain_edit_first_day(self):
        """First shift day a captain may still edit: today plus the configured
        number of previous days (company setting, default 3)."""
        company = self.employee_id.company_id or self.env.company
        days = max(0, company.attendance_captain_edit_days or 0)
        return self._local_day(fields.Datetime.now()) - timedelta(days=days)

    def _captain_edit_window_open(self):
        """True while this shift is inside the captain's configured edit window
        (today plus the company's previous-day allowance)."""
        self.ensure_one()
        start = self.effective_check_in or self.check_in
        if not start:
            return True
        return self._local_day(start) >= self._captain_edit_first_day()

    def _sessions_on_local_day(self, employee, day):
        """Closed and open sessions whose worked time starts on this local day."""
        if not employee or not day:
            return self.browse()
        start = PORTAL_TZ.localize(datetime.combine(day, datetime.min.time()))
        end = start + timedelta(days=1)
        utc_start = start.astimezone(pytz.UTC).replace(tzinfo=None) - timedelta(days=1)
        utc_end = end.astimezone(pytz.UTC).replace(tzinfo=None) + timedelta(days=1)
        found = self.sudo().search([
            ("employee_id", "=", employee.id),
            "|",
            "&", ("check_in", ">=", utc_start), ("check_in", "<", utc_end),
            "&", ("effective_check_in", ">=", utc_start), ("effective_check_in", "<", utc_end),
        ])
        kept = found.filtered(
            lambda attendance: self._local_day(
                attendance.effective_check_in or attendance.check_in
            ) == day
        )
        return self.browse(kept.ids)

    def _other_shifts_hold_regular_hours(self):
        """True when another shift of this employee already took regular hours today."""
        self.ensure_one()
        start = self.effective_check_in or self.check_in
        if not self.employee_id or not start:
            return False
        others = self._sessions_on_local_day(
            self.employee_id, self._local_day(start)
        ) - self
        return any(
            float_compare(other.recognized_regular_hours or 0.0, 0.0, precision_digits=4) > 0
            for other in others
        )

    def _day_standard_hours(self, sessions, company):
        """One standard for the whole local day, preferring an existing snapshot."""
        for attendance in sessions:
            if attendance.standard_hours:
                return attendance.standard_hours
        return company.attendance_standard_hours or 8.0

    def _regular_hours_consumed(self, attendance, remaining, daily_standard, policy_cap, force):
        """How much of the day's remaining standard this session uses up.

        Locked, closed, and denied sessions keep the hours already stored.
        A shift longer than the daily standard plus the overtime cap is a
        forgotten checkout and does not consume the standard.
        """
        if attendance.session_state == "denied":
            return 0.0
        if attendance.session_state == "closed" or (
            not force and self._session_hours_locked(attendance)
        ):
            taken = attendance.recognized_regular_hours or 0.0
            if float_compare(taken, remaining, precision_digits=4) <= 0:
                return taken
            return remaining
        _start, end = attendance._session_bounds()
        if not end:
            return 0.0
        duration = attendance._session_duration()
        if (
            policy_cap
            and float_compare(duration - daily_standard, policy_cap, precision_digits=4) > 0
        ):
            return 0.0
        if float_compare(duration, remaining, precision_digits=4) <= 0:
            return duration
        return remaining

    def _session_hours_locked(self, attendance):
        """Captain/HR hour decisions and pending corrections are not rewritten."""
        if attendance.session_state == "modification_pending":
            return True
        # The captain who just decided may not be allowed to read the audit row.
        decisions = attendance.sudo().hour_decision_ids
        return bool(decisions.filtered(
            lambda decision: decision.decision_type in (
                "reduce_regular",
                "deny_session",
                "restore_session",
                "undo_deny",
            )
        ))

    def _classify_days(self, force=False):
        """Allocate one daily standard across every shift that shares a local day."""
        day_keys = []
        seen = set()
        for attendance in self:
            start = attendance.effective_check_in or attendance.check_in
            employee = attendance.employee_id
            if not employee or not start:
                continue
            day = self._local_day(start)
            key = (employee.id, day)
            if key in seen:
                continue
            seen.add(key)
            day_keys.append((employee, day))
        limits = {}
        standards = {}
        rows = self.browse()
        force_ids = set(self.ids) if force else set()
        for employee, day in day_keys:
            day_rows = self._sessions_on_local_day(employee, day)
            day_rows |= self.filtered(
                lambda attendance, employee=employee, day=day: (
                    attendance.employee_id == employee
                    and self._local_day(
                        attendance.effective_check_in or attendance.check_in
                    ) == day
                )
            )
            rows |= day_rows
            company = employee.company_id or self.env.company
            policy_cap = company.attendance_overtime_cap_hours or 0.0
            ordered = day_rows.sorted(key=lambda rec: (
                rec.effective_check_in or rec.check_in,
                rec.id,
            ))
            daily_standard = self._day_standard_hours(ordered, company)
            remaining = daily_standard
            for rec in ordered:
                limits[str(rec.id)] = remaining
                standards[str(rec.id)] = daily_standard
                consumed = self._regular_hours_consumed(
                    rec, remaining, daily_standard, policy_cap, rec.id in force_ids,
                )
                remaining -= consumed
                if float_compare(remaining, 0.0, precision_digits=4) < 0:
                    remaining = 0.0
        rows |= self
        # sudo: a captain may not be able to read the other lot's shift, but
        # that shift still uses up this employee's daily standard.
        return rows.sudo().with_context(
            attendance_day_limits_ready=True,
            attendance_regular_limits=limits,
            attendance_day_standards=standards,
            attendance_force_ids=list(force_ids),
        )._classify_session(force=False)

    def _reclassify_local_days(self, employee_days):
        """Recompute siblings left behind when a shift moves to another day."""
        rows = self.browse()
        Employee = self.env["hr.employee"]
        for employee_id, day in employee_days:
            rows |= self._sessions_on_local_day(Employee.browse(employee_id), day)
        if rows:
            rows._classify_session()
        return True

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._classify_session()
        return records

    def write(self, vals):
        photo_fields = {"in_face_image", "out_face_image"} & set(vals)
        punch_photo = self.env.context.get("attendance_punch_photo") and self.env.su
        maintenance = (
            self.env.uid == SUPERUSER_ID
            and self.env.context.get("attendance_event_maintenance")
        )
        if photo_fields and not punch_photo and not maintenance:
            raise UserError(self.env._("Punch photos cannot be changed after the punch."))
        protected = {"check_in", "check_out"} & set(vals)
        if protected and not self.env.context.get("attendance_original_punch"):
            captain_checkout = (
                self.env.context.get("attendance_captain_checkout")
                and protected == {"check_out"}
                and all(not attendance.check_out for attendance in self)
            )
            if not captain_checkout:
                raise UserError(self.env._(
                    "Original check-in and check-out times cannot be changed."
                ))
        if (
            not self.env.context.get("attendance_session_apply")
            and self._DERIVED_SESSION_FIELDS & set(vals)
        ):
            raise UserError(self.env._(
                "Recognized hours are changed only through a session decision."
            ))
        old_days = []
        if "check_in" in vals:
            for attendance in self:
                start = attendance.effective_check_in or attendance.check_in
                if attendance.employee_id and start:
                    old_days.append((
                        attendance.employee_id.id,
                        attendance._local_day(start),
                    ))
        res = super().write(vals)
        if (
            ("check_out" in vals or "check_in" in vals)
            and not self.env.context.get("attendance_session_apply")
        ):
            self._classify_session()
            if old_days:
                current = set()
                for attendance in self:
                    start = attendance.effective_check_in or attendance.check_in
                    if attendance.employee_id and start:
                        current.add((
                            attendance.employee_id.id,
                            attendance._local_day(start),
                        ))
                stale = [item for item in old_days if item not in current]
                if stale:
                    self._reclassify_local_days(stale)
        # The timesheet helper caches per cursor; any site/session edit must
        # invalidate it or a wizard opened earlier keeps the old lot/hours.
        if {
            "check_in", "check_out", "in_department_id", "out_department_id",
            "in_location_id", "out_location_id", "validating_department_manual_id",
            "session_state",
        }.intersection(vals):
            cache = getattr(self.env.cr, "_kv_timesheet_attendance_cache", None)
            if cache:
                cache.clear()
        return res

    def _apply_session_vals(self, vals):
        for attendance in self:
            changes = {}
            for field_name, value in vals.items():
                current = attendance[field_name]
                if isinstance(value, float) or isinstance(current, float):
                    if float_compare(
                        value or 0.0, current or 0.0, precision_digits=4
                    ) == 0:
                        continue
                elif current == value:
                    continue
                changes[field_name] = value
            if changes:
                attendance.with_context(attendance_session_apply=True).sudo().write(
                    changes
                )

    def _classify_session(self, force=False):
        """Set recognized hours from the original or HR-approved bounds.

        A captain decision is left in place unless ``force`` is set by an
        approved boundary correction.

        The company standard is a daily figure. Rounded hours of the same
        employee on the same Asia/Ho_Chi_Minh day are summed, and only the
        excess over that standard becomes overtime. One continuous shift
        still compares its own duration with the full standard.
        """
        if not self:
            return True
        if not self.env.context.get("attendance_day_limits_ready"):
            return self._classify_days(force=force)
        force_ids = set(self.env.context.get("attendance_force_ids") or [])
        if force:
            force_ids.update(self.ids)
        limits = self.env.context.get("attendance_regular_limits") or {}
        day_standards = self.env.context.get("attendance_day_standards") or {}
        Case = self.env["hr.attendance.overtime.case"].sudo()
        now = fields.Datetime.now()
        for attendance in self:
            row_force = attendance.id in force_ids
            if attendance.session_state in ("closed", "denied"):
                continue
            company = attendance.employee_id.company_id or self.env.company
            raw = self._session_elapsed(attendance.check_in, attendance.check_out)
            _start, end = attendance._session_bounds()
            duration = attendance._session_duration()
            has_end = bool(end)
            standard_default = company.attendance_standard_hours or 8.0
            limit_key = str(attendance.id)
            if limit_key in day_standards:
                standard_default = day_standards[limit_key]
            standard = attendance.standard_hours or (standard_default if has_end else 0.0)
            vals = {"raw_elapsed_hours": raw}
            if has_end and not attendance.standard_hours:
                vals["standard_hours"] = standard_default
                standard = standard_default
            daily_standard = day_standards.get(limit_key, standard)
            split_at = limits[limit_key] if limit_key in limits else standard
            # Only captain/HR hour decisions lock auto-classification.
            # confirm_checkout must not freeze payroll at zero forever.
            locked = self._session_hours_locked(attendance) and not row_force
            waiting_correction = (
                attendance.session_state == "modification_pending" and not row_force
            )
            if not has_end:
                if not locked and not waiting_correction:
                    open_hours = self._session_elapsed(attendance.check_in, now)
                    threshold = company.attendance_missing_checkout_hours or 12.0
                    missing = bool(attendance.check_in and open_hours > threshold)
                    vals.update({
                        "session_state": "pending_review" if missing else "active",
                        "exception_code": "missing_checkout" if missing else "none",
                        "recognized_regular_hours": 0.0,
                        "payroll_regular_hours": 0.0,
                        "payroll_overtime_hours": 0.0,
                        "overtime_candidate_hours": 0.0,
                        "overtime_state": "not_required",
                    })
                attendance._apply_session_vals(vals)
                continue
            if locked or waiting_correction:
                attendance._apply_session_vals(vals)
                continue
            policy_cap = company.attendance_overtime_cap_hours or 0.0
            # Forgotten checkout is this shift's own length against the full
            # daily standard. An earlier shift must not turn a normal later
            # shift into a missing checkout, and must not hide a forgotten one.
            own_excess = duration - daily_standard
            if (
                policy_cap
                and float_compare(own_excess, policy_cap, precision_digits=4) > 0
            ):
                vals.update({
                    "session_state": "pending_review",
                    "exception_code": "missing_checkout",
                    "recognized_regular_hours": 0.0,
                    "payroll_regular_hours": 0.0,
                    "overtime_candidate_hours": 0.0,
                    "payroll_overtime_hours": 0.0,
                    "overtime_state": "not_required",
                })
                attendance._apply_session_vals(vals)
                case = attendance.overtime_case_ids[:1]
                if case and case.state != "closed":
                    case.sudo().write({
                        "candidate_hours": 0.0,
                        "captain_hours": 0.0,
                        "hr_hours": 0.0,
                        "payroll_hours": 0.0,
                        "state": "not_required",
                    })
                continue
            if float_compare(duration, split_at, precision_digits=4) <= 0:
                corrected = bool(attendance.effective_check_in or attendance.effective_check_out)
                vals.update({
                    "session_state": "corrected" if corrected else "validated",
                    "exception_code": "none",
                    "recognized_regular_hours": duration,
                    "payroll_regular_hours": duration,
                    "overtime_candidate_hours": 0.0,
                    "payroll_overtime_hours": 0.0,
                    "overtime_state": "not_required",
                })
                attendance._apply_session_vals(vals)
                case = attendance.overtime_case_ids[:1]
                # Captain-final overtime stays editable until the session is closed.
                if case and case.state != "closed":
                    case.sudo().write({
                        "candidate_hours": 0.0,
                        "captain_hours": 0.0,
                        "hr_hours": 0.0,
                        "payroll_hours": 0.0,
                        "state": "not_required",
                    })
                continue
            candidate = duration - split_at
            case = attendance.overtime_case_ids[:1]
            captain_decided = bool(case) and case.state not in ("pending_captain", "not_required")
            corrected = bool(attendance.effective_check_in or attendance.effective_check_out)
            approved_corrections = attendance.correction_ids.filtered(
                lambda item: item.state == "approved"
            )
            # Only auto-approve OT after a real boundary correction. Plain
            # force=True (maintenance reclassify) must not invent approvals.
            auto_approve_ot = bool(
                self.env.context.get("attendance_auto_approve_overtime")
                or (row_force and approved_corrections)
            )
            if (
                auto_approve_ot
                and (not captain_decided or case.state == "captain_reviewed")
            ):
                cap = candidate
                if policy_cap:
                    cap = min(cap, policy_cap)
                attendance._apply_session_vals({
                    **vals,
                    "session_state": "corrected" if corrected else "validated",
                    "exception_code": "none",
                    "recognized_regular_hours": split_at,
                    "payroll_regular_hours": split_at,
                    "overtime_candidate_hours": candidate,
                    "payroll_overtime_hours": 0.0,
                    "overtime_state": "pending_captain",
                    "standard_hours": daily_standard or standard,
                })
                case = Case._ensure_case(attendance, candidate)
                if case.state != "closed":
                    case.sudo().write({
                        "candidate_hours": candidate,
                        "payroll_hours": 0.0,
                        "state": "pending_captain" if case.state == "not_required" else case.state,
                    })
                    actor_id = self.env.uid
                    last_correction = approved_corrections.filtered(
                        lambda item: item.decider_id
                    )[:1]
                    if last_correction:
                        actor_id = last_correction.decider_id.id
                    case.sudo().action_record_captain(
                        hours=cap,
                        reason=self.env._("Time correction"),
                        rejected=False,
                        actor_id=actor_id,
                    )
                continue
            if captain_decided:
                payroll_ot = case.payroll_hours or 0.0
                # After a non-correction force reclassify, keep the prior
                # captain decision but never leave OT above the new candidate.
                if row_force and case.state == "captain_reviewed":
                    cap = candidate
                    if policy_cap:
                        cap = min(cap, policy_cap)
                    payroll_ot = min(case.captain_hours or 0.0, cap)
                    case.sudo().write({
                        "candidate_hours": candidate,
                        "captain_hours": payroll_ot,
                        "hr_hours": payroll_ot,
                        "payroll_hours": payroll_ot,
                    })
                elif (
                    case.state == "captain_reviewed"
                    and float_compare(payroll_ot, candidate, precision_digits=4) > 0
                ):
                    # An earlier shift took part of the daily standard, so this
                    # shift's overtime shrank. Do not keep the old approval on
                    # top of the new day total.
                    payroll_ot = candidate
                    case.sudo().write({
                        "candidate_hours": candidate,
                        "captain_hours": payroll_ot,
                        "hr_hours": payroll_ot,
                        "payroll_hours": payroll_ot,
                    })
                vals.update({
                    "session_state": "corrected" if corrected else "validated",
                    "exception_code": "none",
                    "recognized_regular_hours": split_at,
                    "payroll_regular_hours": split_at,
                    "overtime_candidate_hours": candidate,
                    "payroll_overtime_hours": payroll_ot if case.state == "captain_reviewed" else attendance.payroll_overtime_hours,
                    "overtime_state": case.state,
                })
                attendance._apply_session_vals(vals)
                continue
            vals.update({
                "session_state": "pending_review",
                "exception_code": "excessive_duration",
                "recognized_regular_hours": split_at,
                "payroll_regular_hours": split_at,
                "overtime_candidate_hours": candidate,
                "payroll_overtime_hours": 0.0,
                "overtime_state": "pending_captain",
            })
            attendance._apply_session_vals(vals)
            Case._ensure_case(attendance, candidate)
        return True

    @api.model
    def _repair_false_bot_time_correction_overtime(self):
        """Undo OT approvals invented by maintenance reclassify (OdooBot).

        A prior bug treated every force reclassify as a time correction and
        auto-approved overtime as OdooBot. Restore those shifts to the captain
        queue, or reinstate the last real captain decision when one exists.
        """
        bot = self.env.ref("base.user_root")
        Case = self.env["hr.attendance.overtime.case"].sudo()
        cases = Case.search([
            ("captain_user_id", "=", bot.id),
            ("captain_reason", "=", "Time correction"),
            ("state", "=", "captain_reviewed"),
        ])
        repaired = 0
        restored = 0
        for case in cases:
            attendance = case.attendance_id
            if attendance.correction_ids.filtered(lambda item: item.state == "approved"):
                continue
            if attendance.session_state == "closed":
                continue
            prior = case.decision_ids.filtered(
                lambda decision: (
                    decision.decision_type == "captain_approve"
                    and decision.user_id
                    and decision.user_id != bot
                )
            ).sorted("id")
            if prior:
                last = prior[-1]
                case.action_record_captain(
                    hours=last.hours_after or 0.0,
                    reason=last.reason or self.env._("Captain decision"),
                    rejected=False,
                    actor_id=last.user_id.id,
                )
                restored += 1
                continue
            company = attendance.employee_id.company_id or self.env.company
            standard = attendance.standard_hours or company.attendance_standard_hours or 8.0
            candidate = attendance.overtime_candidate_hours or case.candidate_hours or 0.0
            attendance._apply_session_vals({
                "session_state": "pending_review",
                "exception_code": "excessive_duration",
                "recognized_regular_hours": standard,
                "payroll_regular_hours": standard,
                "overtime_candidate_hours": candidate,
                "payroll_overtime_hours": 0.0,
                "overtime_state": "pending_captain",
                "standard_hours": standard,
            })
            case.write({
                "candidate_hours": candidate,
                "captain_hours": 0.0,
                "captain_user_id": False,
                "captain_at": False,
                "captain_reason": False,
                "payroll_hours": 0.0,
                "hr_hours": 0.0,
                "hr_user_id": False,
                "hr_at": False,
                "hr_note": False,
                "state": "pending_captain",
            })
            repaired += 1
        return {"repaired": repaired, "restored": restored}

    @api.model
    def _release_reviewed_overtime_sessions(self):
        """Drop overtime shifts from the captain queue once a captain has decided.

        Older approvals stored the overtime decision but left the session in
        Pending Review, so the shift stayed on Sessions To Review.
        Also finalizes overtime and corrections that were still waiting for HR.
        """
        self.env["hr.attendance.overtime.case"].sudo()._finalize_pending_hr_overtime()
        self.env["hr.attendance.correction"].sudo()._finalize_pending_corrections()
        stuck = self.sudo().search([
            ("session_state", "=", "modification_pending"),
            ("correction_ids.state", "=", "approved"),
        ])
        if stuck:
            stuck.with_context(
                attendance_auto_approve_overtime=True,
            )._classify_session(force=True)
        # Reclassify overtime queues that are longer than standard + OT cap.
        oversized = self.sudo().search([
            ("session_state", "=", "pending_review"),
            ("exception_code", "=", "excessive_duration"),
            ("overtime_state", "=", "pending_captain"),
            ("check_out", "!=", False),
        ])
        if oversized:
            oversized._classify_session(force=True)
        sessions = self.sudo().search([
            ("session_state", "=", "pending_review"),
            ("exception_code", "=", "excessive_duration"),
            ("overtime_state", "not in", ["not_required", "pending_captain"]),
        ])
        for attendance in sessions:
            corrected = bool(attendance.effective_check_in or attendance.effective_check_out)
            attendance._apply_session_vals({
                "session_state": "corrected" if corrected else "validated",
                "exception_code": "none",
            })
        self._repair_capped_reduce_payroll()
        return True

    @api.model
    def _repair_capped_reduce_payroll(self):
        """Re-apply reduce decisions whose payroll was clipped by the OT policy cap."""
        Decision = self.env["hr.attendance.hour.decision"].sudo()
        decisions = Decision.search([("decision_type", "=", "reduce_regular")])
        by_attendance = {}
        for decision in decisions:
            current = by_attendance.get(decision.attendance_id.id)
            if not current or decision.decided_at >= current.decided_at:
                by_attendance[decision.attendance_id.id] = decision
        for decision in by_attendance.values():
            attendance = decision.attendance_id
            if attendance.session_state in ("closed", "denied"):
                continue
            target = decision.regular_after or 0.0
            paid = (attendance.payroll_regular_hours or 0.0) + (attendance.payroll_overtime_hours or 0.0)
            if float_compare(target, paid, precision_digits=2) <= 0:
                continue
            duration = attendance._session_duration()
            if float_compare(duration, 0.0, precision_digits=4) <= 0:
                continue
            attendance._reapply_reduce_after_correction()
        return True

    @api.model
    def _checkout_watch_domain(self):
        """Open shifts whose missing check-out flag follows the clock."""
        return [
            ("check_out", "=", False),
            ("effective_check_out", "=", False),
            ("session_state", "in", ["active", "pending_review"]),
        ]

    def _checkout_overdue(self, now):
        """True when this open shift is past its company's missing check-out hours."""
        self.ensure_one()
        company = self.employee_id.company_id or self.env.company
        threshold = company.attendance_missing_checkout_hours or 12.0
        # _classify_session counts from check_in, so a corrected earlier start
        # alone does not flag the shift.
        start = max(self.check_in, self.effective_check_in or self.check_in)
        return self._session_elapsed(start, now) > threshold

    @api.model
    def _cron_flag_missing_checkout(self):
        open_sessions = self.sudo().search(self._checkout_watch_domain())
        now = fields.Datetime.now()
        changed = self.env["hr.attendance"].sudo()
        for attendance in open_sessions:
            if not attendance.check_in:
                continue
            missing = attendance._checkout_overdue(now)
            expected_exception = "missing_checkout" if missing else "none"
            expected_state = "pending_review" if missing else "active"
            if (
                attendance.exception_code == expected_exception
                and attendance.session_state == expected_state
            ):
                continue
            changed |= attendance
        if changed:
            changed._classify_session()

    def _ensure_session_open(self):
        self.ensure_one()
        if self.session_state == "closed":
            raise UserError(self.env._("A closed session cannot be changed."))

    def _can_set_recognized_hours(self):
        """Captain/HR may set a recognized total on open, non-denied shifts.

        Missing check-out is allowed: applying recognized hours auto-closes
        the punch from check-in + recognized total (capped at now).
        """
        self.ensure_one()
        return self.session_state not in ("closed", "denied")

    def _checkout_from_recognized_hours(self, hours):
        """Proposed check-out when the employee never punched out."""
        self.ensure_one()
        start = self.effective_check_in or self.check_in
        if not start:
            raise UserError(self.env._("A check-in time is required."))
        hours = self._round_worked_hours(hours)
        if float_compare(hours, 0.0, precision_digits=4) <= 0:
            raise UserError(self.env._(
                "Recognized hours must be positive to close a missing checkout."
            ))
        checkout = start + timedelta(hours=hours)
        now = fields.Datetime.now()
        if checkout > now:
            checkout = now
        if checkout <= start:
            checkout = start + timedelta(minutes=1)
        return checkout

    def _auto_checkout_for_recognized_hours(self, hours):
        """Close an open punch before applying recognized hours."""
        self.ensure_one()
        if self.check_out or self.effective_check_out:
            return False
        checkout = self._checkout_from_recognized_hours(hours)
        return self._close_open_punch(checkout)

    def _current_recognized_total(self):
        """Hours currently counted for payroll, else elapsed duration.

        Pending overtime has payroll OT of 0, so use elapsed (or regular +
        candidate) rather than showing only the standard regular hours.
        """
        self.ensure_one()
        payroll = (self.payroll_regular_hours or 0.0) + (self.payroll_overtime_hours or 0.0)
        if self.overtime_state in ("pending_captain", "pending_hr_review"):
            if self._session_bounds()[1]:
                return self._session_duration()
            candidate = self.overtime_candidate_hours or 0.0
            return (self.payroll_regular_hours or 0.0) + candidate
        if float_compare(payroll, 0.0, precision_digits=4) > 0:
            return payroll
        if self._session_bounds()[1]:
            return self._session_duration()
        return self.recognized_regular_hours or 0.0

    def _session_actor_role(self):
        user = self.env.user
        if user.has_group("hr_attendance.group_hr_attendance_officer"):
            return "hr"
        if user.has_group("hr_attendance_portal.group_hr_attendance_site_captain"):
            return "captain"
        raise AccessError(self.env._("You cannot change recognized hours."))

    def _check_session_visible(self):
        self.ensure_one()
        self.check_access("read")

    def _check_session_decidable(self):
        """Block captain actions on mirror lots and outside the edit window."""
        self.ensure_one()
        if self.env.user.has_group("hr_attendance.group_hr_attendance_officer"):
            return
        if not self._user_owns_validating_lot():
            department = self.validating_department_id
            # sudo only the label. The id is already known; reading the name
            # as the captain raises AccessError on a lot outside their tree.
            lot = department.sudo().display_name if department else "?"
            raise AccessError(self.env._(
                "This cross-site shift is validated at %(lot)s. You can view it only.",
                lot=lot,
            ))
        if not self._captain_edit_window_open():
            raise UserError(self.env._(
                "Captains can only change shifts from %(first)s to today. "
                "Only HR can change older shifts.",
                first=format_user_date(self.env, self._captain_edit_first_day()),
            ))

    def _require_reason(self, reason):
        reason = (reason or "").strip()
        if not reason:
            raise UserError(self.env._("A reason is required."))
        return reason

    def _suggested_checkout(self):
        """Default checkout when the employee never punched out."""
        self.ensure_one()
        company = self.employee_id.company_id or self.env.company
        standard = company.attendance_standard_hours or 8.0
        suggested = self.check_in + timedelta(hours=standard)
        now = fields.Datetime.now()
        if suggested > now:
            suggested = now
        if suggested <= self.check_in:
            suggested = self.check_in + timedelta(minutes=1)
        return suggested

    def _close_open_punch(self, check_out):
        """Write the original check-out once so the employee is checked out."""
        self.ensure_one()
        if self.check_out:
            return False
        if not check_out:
            raise UserError(self.env._("A checkout time is required."))
        if check_out <= self.check_in:
            raise UserError(self.env._("Checkout must be after check-in."))
        if check_out > fields.Datetime.now():
            raise UserError(self.env._("Checkout cannot be in the future."))
        self.with_context(attendance_captain_checkout=True).sudo().write({
            "check_out": check_out,
            "out_mode": "manual",
        })
        return True

    def action_deny_session(self, reason=None):
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        self._ensure_session_open()
        role = self._session_actor_role()
        reason = (reason or "").strip() or self.env._("Deny Session")
        before = self.recognized_regular_hours
        self.env["hr.attendance.hour.decision"].sudo().create({
            "attendance_id": self.id,
            "decision_type": "deny_session",
            "regular_before": before,
            "regular_after": 0.0,
            "reason": reason,
            "user_id": self.env.uid,
            "role": role,
        })
        self._apply_session_vals({
            "session_state": "denied",
            "recognized_regular_hours": 0.0,
            "payroll_regular_hours": 0.0,
            "payroll_overtime_hours": 0.0,
        })
        case = self.overtime_case_ids[:1]
        if case and case.state not in ("closed",):
            case.sudo().action_record_captain(
                hours=0.0,
                reason=reason,
                rejected=True,
                from_session_deny=True,
                actor_id=self.env.uid,
            )
        # Close the open punch so the employee is no longer "at work".
        if not self.check_out:
            checkout = fields.Datetime.now()
            if checkout <= self.check_in:
                checkout = self.check_in + timedelta(minutes=1)
            self._close_open_punch(checkout)
        self._classify_session()
        return True

    def _last_reduce_hours(self):
        """Latest captain/HR reduce decision, if any."""
        self.ensure_one()
        decision = self.hour_decision_ids.filtered(
            lambda item: item.decision_type == "reduce_regular"
        )[:1]
        return decision.regular_after if decision else False

    def _reapply_reduce_after_correction(self):
        """Keep an explicit reduce decision after bounds change.

        Force reclassification uses the new punch window. If a captain already
        set recognized hours, clamp that figure to the new duration and write
        payroll again so OT/regular do not snap back to the raw elapsed time.
        """
        for attendance in self:
            if attendance.session_state in ("closed", "denied"):
                continue
            reduced = attendance._last_reduce_hours()
            if reduced is False:
                continue
            duration = attendance._session_duration()
            if float_compare(duration, 0.0, precision_digits=4) <= 0:
                continue
            target = min(reduced, duration)
            decision = attendance.hour_decision_ids.filtered(
                lambda item: item.decision_type == "reduce_regular"
            )[:1]
            reason = (decision.reason if decision else "") or self.env._("Time correction")
            # Avoid duplicating the decision row: call the core writer with the
            # same actor context by reusing action_set_recognized_hours after removing
            # the lock briefly is heavy; apply payroll directly here instead.
            company = attendance.employee_id.company_id or self.env.company
            standard = attendance.standard_hours or company.attendance_standard_hours or 8.0
            corrected = bool(attendance.effective_check_in or attendance.effective_check_out)
            session_state = "corrected" if corrected else "validated"
            Case = self.env["hr.attendance.overtime.case"].sudo()
            if float_compare(target, standard, precision_digits=4) <= 0:
                attendance._apply_session_vals({
                    "session_state": session_state,
                    "exception_code": "none",
                    "recognized_regular_hours": target,
                    "payroll_regular_hours": target,
                    "overtime_candidate_hours": 0.0,
                    "payroll_overtime_hours": 0.0,
                    "overtime_state": "not_required",
                    "standard_hours": standard,
                })
                case = attendance.overtime_case_ids[:1]
                if case and case.state != "closed":
                    case.sudo().write({
                        "candidate_hours": 0.0,
                        "captain_hours": 0.0,
                        "hr_hours": 0.0,
                        "payroll_hours": 0.0,
                        "state": "not_required",
                    })
                continue
            candidate = target - standard
            attendance._apply_session_vals({
                "session_state": session_state,
                "exception_code": "none",
                "recognized_regular_hours": standard,
                "payroll_regular_hours": standard,
                "overtime_candidate_hours": candidate,
                "payroll_overtime_hours": 0.0,
                "standard_hours": standard,
            })
            case = Case._ensure_case(attendance, candidate)
            case.sudo().write({
                "candidate_hours": candidate,
                "state": "pending_captain",
                "payroll_hours": 0.0,
            })
            case.sudo().action_record_captain(
                hours=candidate,
                reason=reason,
                rejected=False,
                actor_id=decision.user_id.id if decision else self.env.uid,
                skip_cap=True,
            )
        return True

    def action_set_recognized_hours(self, hours, reason):
        """Captain sets total recognized time; the shift leaves the review queue.

        Hours may exceed the standard day or elapsed punch time when business
        requires crediting more than the raw clock. Regular hours stay at the
        standard; the excess becomes overtime already decided by the captain
        and counted for payroll.
        """
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        self._ensure_session_open()
        if self.session_state == "denied":
            raise UserError(self.env._(
                "A denied session cannot have recognized hours changed."
            ))
        role = self._session_actor_role()
        reason = self._require_reason(reason)
        company = self.employee_id.company_id or self.env.company
        standard = self.standard_hours or company.attendance_standard_hours or 8.0
        hours = self._round_worked_hours(hours)
        _start, end = self._session_bounds()
        if not end:
            if not self._auto_checkout_for_recognized_hours(hours):
                raise UserError(self.env._(
                    "Confirm checkout before setting recognized hours."
                ))
            _start, end = self._session_bounds()
        if float_compare(hours, 0.0, precision_digits=4) < 0:
            raise UserError(self.env._("Recognized hours cannot be negative."))
        before = self.recognized_regular_hours
        self.env["hr.attendance.hour.decision"].sudo().create({
            "attendance_id": self.id,
            "decision_type": "reduce_regular",
            "regular_before": before,
            "regular_after": hours,
            "reason": reason,
            "user_id": self.env.uid,
            "role": role,
        })
        existing_case = self.overtime_case_ids[:1]
        if existing_case and existing_case.state == "closed":
            raise UserError(self.env._("A closed session cannot be changed."))
        corrected = bool(self.effective_check_in or self.effective_check_out)
        session_state = "corrected" if corrected else "validated"
        Case = self.env["hr.attendance.overtime.case"].sudo()
        if float_compare(hours, standard, precision_digits=4) <= 0:
            self._apply_session_vals({
                "session_state": session_state,
                "exception_code": "none",
                "recognized_regular_hours": hours,
                "payroll_regular_hours": hours,
                "overtime_candidate_hours": 0.0,
                "payroll_overtime_hours": 0.0,
                "overtime_state": "not_required",
            })
            if existing_case:
                existing_case.sudo().write({
                    "candidate_hours": 0.0,
                    "captain_hours": 0.0,
                    "hr_hours": 0.0,
                    "payroll_hours": 0.0,
                    "state": "not_required",
                    "captain_user_id": self.env.uid,
                    "captain_at": fields.Datetime.now(),
                    "captain_reason": reason,
                })
            self._classify_session()
            return True
        candidate = hours - standard
        self._apply_session_vals({
            "session_state": session_state,
            "exception_code": "none",
            "recognized_regular_hours": standard,
            "payroll_regular_hours": standard,
            "overtime_candidate_hours": candidate,
            "payroll_overtime_hours": 0.0,
            "standard_hours": standard,
        })
        case = Case._ensure_case(self, candidate)
        # Captain-entered total is payroll truth for forgotten-checkout reduces;
        # do not silently clip overtime to the automatic policy cap.
        case.sudo().write({
            "candidate_hours": candidate,
            "state": "pending_captain",
            "payroll_hours": 0.0,
        })
        case.sudo().action_record_captain(
            hours=candidate,
            reason=reason,
            rejected=False,
            actor_id=self.env.uid,
            skip_cap=True,
        )
        self._classify_session()
        return True

    def action_reduce_regular(self, hours, reason):
        """Deprecated alias for :meth:`action_set_recognized_hours`."""
        return self.action_set_recognized_hours(hours, reason)

    def action_restore_session(self, hours, reason):
        self.ensure_one()
        self._check_session_visible()
        self._ensure_session_open()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can restore a denied session."))
        return self._apply_restore_or_undo_deny(hours, reason, "restore_session", "hr")

    def action_undo_deny_session(self, hours, reason):
        """Let the denying captain (or HR) reverse a mistaken deny from the approved list."""
        self.ensure_one()
        self._check_session_visible()
        self._ensure_session_open()
        if self.session_state != "denied":
            raise UserError(self.env._("Only a denied session can be undone."))
        role = self._session_actor_role()
        deny = self.hour_decision_ids.filtered(
            lambda d: d.decision_type == "deny_session"
        )[:1]
        if role == "captain":
            self._check_session_decidable()
            if not deny or deny.user_id != self.env.user:
                raise AccessError(self.env._(
                    "Only the captain who denied this session can undo it."
                ))
        reason = self._require_reason(reason)
        return self._apply_restore_or_undo_deny(hours, reason, "undo_deny", role)

    def _apply_restore_or_undo_deny(self, hours, reason, decision_type, role):
        self.ensure_one()
        reason = self._require_reason(reason)
        cap = self._max_regular_hours()
        if float_compare(hours, 0.0, precision_digits=4) < 0 or float_compare(hours, cap, precision_digits=4) > 0:
            raise UserError(self.env._(
                "Restored hours cannot exceed the standard hours or the elapsed time."
            ))
        before = self.recognized_regular_hours
        self.env["hr.attendance.hour.decision"].sudo().create({
            "attendance_id": self.id,
            "decision_type": decision_type,
            "regular_before": before,
            "regular_after": hours,
            "reason": reason,
            "user_id": self.env.uid,
            "role": role,
        })
        corrected = bool(self.effective_check_in or self.effective_check_out)
        self._apply_session_vals({
            "session_state": "corrected" if corrected else "validated",
            "recognized_regular_hours": hours,
            "payroll_regular_hours": hours,
        })
        self._classify_session()
        return True

    def action_captain_overtime(self, hours, reason, rejected=False):
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        self._ensure_session_open()
        if self.session_state == "denied":
            raise UserError(self.env._("A denied session has no overtime to review."))
        self._session_actor_role()
        reason = self._require_reason(reason)
        case = self.overtime_case_ids[:1]
        if not case:
            raise UserError(self.env._("This session has no overtime to review."))
        case.sudo().action_record_captain(
            hours=hours, reason=reason, rejected=rejected, actor_id=self.env.uid
        )
        return True

    def action_hr_overtime(self, hours, note, discrepancy=False):
        self.ensure_one()
        self._check_session_visible()
        self._ensure_session_open()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can review overtime."))
        note = self._require_reason(note)
        case = self.overtime_case_ids[:1]
        if not case:
            raise UserError(self.env._("This session has no overtime to review."))
        case.sudo().action_record_hr(
            hours=hours, note=note, discrepancy=discrepancy, actor_id=self.env.uid
        )
        return True

    def action_request_correction(self, correction_type, proposed, reason, attachment=False):
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        self._ensure_session_open()
        self._session_actor_role()
        return self.env["hr.attendance.correction"].sudo().submit_for(
            self,
            correction_type,
            proposed,
            reason,
            attachment=attachment,
            requester_id=self.env.uid,
        )

    def action_close_session(self):
        self.ensure_one()
        self._check_session_visible()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can close a session."))
        if self.session_state == "closed":
            return True
        case = self.overtime_case_ids[:1]
        self._apply_session_vals({
            "closed_from_session_state": self.session_state,
            "closed_from_overtime_state": self.overtime_state,
            "session_state": "closed",
            "overtime_state": "closed" if case else self.overtime_state,
        })
        if case:
            case.sudo().write({
                "closed_from_state": case.state,
                "state": "closed",
            })
        return True

    def action_reopen_session(self):
        """Unlock a closed shift and put back the status it had before closing."""
        self.ensure_one()
        self._check_session_visible()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can reopen a closed session."))
        if self.session_state != "closed":
            return True
        case = self.overtime_case_ids[:1]
        session_state = self.closed_from_session_state or "validated"
        overtime_state = self.closed_from_overtime_state or self.overtime_state
        if overtime_state == "closed":
            overtime_state = case.closed_from_state if case and case.closed_from_state else "not_required"
        self._apply_session_vals({
            "session_state": session_state,
            "overtime_state": overtime_state,
            "closed_from_session_state": False,
            "closed_from_overtime_state": False,
        })
        if case:
            case.sudo().write({
                "state": case.closed_from_state or overtime_state,
                "closed_from_state": False,
            })
        return True

    def action_confirm_checkout(self, check_out, reason):
        """Deprecated alias: close a forgotten checkout via time correction."""
        self.ensure_one()
        return self.action_request_correction("check_out", check_out, reason)

    def action_open_confirm_checkout_wizard(self):
        """Deprecated: captains should use Adjust Work Hours instead."""
        return self.action_open_correction_wizard()

    def action_open_deny_wizard(self):
        return self._open_hour_wizard("deny_session")

    def action_open_reduce_wizard(self):
        return self.with_context(
            default_adjustment_mode="recognized",
        ).action_open_correction_wizard()

    def action_open_restore_wizard(self):
        return self._open_hour_wizard("restore_session")

    def action_open_undo_deny_wizard(self):
        self.ensure_one()
        if not self.can_undo_deny:
            raise AccessError(self.env._("You cannot undo this denied session."))
        return self._open_hour_wizard("undo_deny")

    def _open_hour_wizard(self, decision_type):
        self.ensure_one()
        self._check_session_visible()
        if decision_type != "undo_deny":
            self._check_session_decidable()
        elif not self.env.user.has_group("hr_attendance.group_hr_attendance_officer"):
            self._check_session_decidable()
        self._ensure_session_open()
        if decision_type == "undo_deny" and self.session_state != "denied":
            raise UserError(self.env._("Only a denied session can be undone."))
        default_hours = self.recognized_regular_hours
        if decision_type == "reduce_regular" and self._session_bounds()[1]:
            default_hours = self._current_recognized_total()
        elif decision_type in ("undo_deny", "restore_session") and self._session_bounds()[1]:
            default_hours = self._session_duration()
            default_hours = min(default_hours, self._max_regular_hours())
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Session Decision"),
            "res_model": "hr.attendance.hour.wizard",
            "view_mode": "form",
            # call_kw does not run clean_action, so the client needs views
            # before action.views.map. call_button still fills this itself.
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_attendance_id": self.id,
                "default_decision_type": decision_type,
                "default_hours": default_hours,
            },
        }

    def _overtime_waiting_for_hr(self):
        return self.filtered(lambda attendance: (
            attendance.session_state != "closed"
            and attendance.overtime_state == "pending_hr_review"
            and attendance.overtime_case_ids
        ))

    def action_open_bulk_hr_overtime_wizard(self):
        """Approve every selected shift at the hours the captain already accepted."""
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can review overtime."))
        waiting = self._overtime_waiting_for_hr()
        if not waiting:
            raise UserError(self.env._(
                "No selected shift is waiting for HR overtime review."
            ))
        for attendance in waiting:
            attendance._check_session_visible()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Approve Selected Overtime"),
            "res_model": "hr.attendance.overtime.hr.bulk.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_attendance_ids": [(6, 0, waiting.ids)],
            },
        }

    def _overtime_waiting_for_captain(self):
        return self.filtered(lambda attendance: (
            attendance.session_state not in ("closed", "denied")
            and attendance.overtime_state == "pending_captain"
            and attendance.overtime_case_ids
        ))

    def action_open_bulk_overtime_wizard(self):
        """Open one decision for every selected shift that is waiting on the captain."""
        waiting = self._sessions_captain_can_decide()._overtime_waiting_for_captain()
        if not waiting:
            raise UserError(self.env._(
                "No selected shift is waiting for overtime approval."
            ))
        for attendance in waiting:
            attendance._check_session_visible()
            attendance._check_session_decidable()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Approve Selected Overtime"),
            "res_model": "hr.attendance.overtime.bulk.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_attendance_ids": [(6, 0, waiting.ids)],
                "default_rejected": False,
            },
        }

    def action_open_overtime_wizard(self):
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Overtime Decision"),
            "res_model": "hr.attendance.overtime.wizard",
            "view_mode": "form",
            # call_kw does not run clean_action, so the client needs views
            # before action.views.map. call_button still fills this itself.
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_attendance_id": self.id,
                "default_hours": self.overtime_candidate_hours,
            },
        }

    def action_open_hr_overtime_wizard(self):
        self.ensure_one()
        self._check_session_visible()
        case = self.overtime_case_ids[:1]
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("HR Overtime Review"),
            "res_model": "hr.attendance.overtime.hr.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_attendance_id": self.id,
                "default_hours": case.captain_hours if case else 0.0,
            },
        }

    def _corrections_waiting(self):
        pending = self.env["hr.attendance.correction"].sudo().search([
            ("attendance_id", "in", self.ids),
            ("state", "=", "pending"),
        ]).mapped("attendance_id")
        return self.filtered(lambda attendance: (
            attendance.session_state != "closed"
            and attendance not in pending
        ))

    def action_open_bulk_correction_wizard(self):
        """Ask HR to correct several selected shifts in one request."""
        waiting = self._sessions_captain_can_decide()._corrections_waiting()
        if not waiting:
            raise UserError(self.env._(
                "No selected shift can be sent for a time correction."
            ))
        for attendance in waiting:
            attendance._check_session_visible()
            attendance._check_session_decidable()
        lines = [
            (0, 0, {
                "attendance_id": attendance.id,
                "proposed_value": (
                    attendance.check_out
                    or attendance.effective_check_out
                    or attendance._suggested_checkout()
                ),
            })
            for attendance in waiting
        ]
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Request Time Correction"),
            "res_model": "hr.attendance.correction.bulk.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_line_ids": lines,
                "default_correction_type": "check_out",
            },
        }

    def _sessions_waiting_for_reduce(self):
        return self.filtered(lambda attendance: (
            attendance.session_state not in ("closed", "denied")
            and bool(attendance._session_bounds()[1])
        ))

    def action_open_bulk_reduce_wizard(self):
        """Reduce recognized hours for several selected shifts at once."""
        waiting = self._sessions_captain_can_decide()._sessions_waiting_for_reduce()
        if not waiting:
            raise UserError(self.env._("No selected shift can have hours reduced."))
        for attendance in waiting:
            attendance._check_session_visible()
            attendance._check_session_decidable()
        first = waiting[:1]
        company = first.employee_id.company_id or self.env.company
        default_hours = first.standard_hours or company.attendance_standard_hours or 8.0
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Reduce Selected Hours"),
            "res_model": "hr.attendance.reduce.bulk.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_attendance_ids": [(6, 0, waiting.ids)],
                "default_hours": default_hours,
            },
        }

    def action_open_correction_wizard(self):
        self.ensure_one()
        self._check_session_visible()
        self._check_session_decidable()
        self._ensure_session_open()
        proposed_out = (
            self.effective_check_out
            or self.check_out
            or self._suggested_checkout()
        )
        proposed_in = self.effective_check_in or self.check_in
        mode = self.env.context.get("default_adjustment_mode") or "punch"
        if not self._can_set_recognized_hours():
            mode = "punch"
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Adjust Work Hours"),
            "res_model": "hr.attendance.correction.wizard",
            "view_mode": "form",
            # call_kw does not run clean_action, so the client needs views
            # before action.views.map. call_button still fills this itself.
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_attendance_id": self.id,
                "default_adjustment_mode": mode,
                "default_proposed_check_in": proposed_in,
                "default_proposed_check_out": proposed_out,
                "default_recognized_hours": self._current_recognized_total(),
                "default_elapsed_hours": (
                    self._session_duration() if self._session_bounds()[1] else 0.0
                ),
                "default_can_set_recognized_hours": self._can_set_recognized_hours(),
            },
        }

    def action_open_transfer_validating_wizard(self):
        self.ensure_one()
        self._check_session_visible()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can transfer validating lot ownership."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Transfer Validating Lot"),
            "res_model": "hr.attendance.validating.transfer.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_attendance_id": self.id,
                "default_department_id": self.validating_department_id.id,
            },
        }

    def action_hr_transfer_validating_department(self, department, reason):
        self.ensure_one()
        if self._session_actor_role() != "hr":
            raise AccessError(self.env._("Only HR can transfer validating lot ownership."))
        if not department:
            raise UserError(self.env._("Choose the new parking lot."))
        department.sudo().with_user(self.env.user).check_access("read")
        reason = self._require_reason(reason)
        before = self.validating_department_id
        if before == department:
            raise UserError(self.env._("The validating lot is already assigned to this department."))
        self.env["hr.attendance.hour.decision"].sudo().create({
            "attendance_id": self.id,
            "decision_type": "transfer_validating",
            "regular_before": self.recognized_regular_hours,
            "regular_after": self.recognized_regular_hours,
            "reason": reason,
            "user_id": self.env.uid,
            "role": "hr",
            "validating_department_before_id": before.id if before else False,
            "validating_department_after_id": department.id,
        })
        self.sudo().write({"validating_department_manual_id": department.id})
        return True
