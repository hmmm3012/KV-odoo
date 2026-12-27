# -*- coding: utf-8 -*-

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError

from .attendance_photo_preview import (
    EVENT_PHOTO_PREVIEW_FIELDS,
    FULL_PHOTO_GROUPS_SPEC,
    PREVIEW_PHOTO_GROUPS_SPEC,
    captain_photo_preview,
)


# Fields that are noise for a department captain's daily attendance work.
CAPTAIN_EVENT_FORM_HIDDEN_FIELDS = (
    "department_id",
    "client_channel",
    "suspected_script",
    "client_ua_class",
    "client_signals",
    "user_agent",
    "ip_address",
    "request_id",
    "device_id",
    "latitude",
    "longitude",
    "gps_accuracy",
    "distance_meters",
    "face_count",
    "face_cosine",
    "face_luma",
    "face_mask_score",
    "face_mask_checked",
    "face_check_skipped",
    "face_enrollment_id",
    "reviewed_by",
    "reviewed_at",
    "review_note",
)
CAPTAIN_EVENT_LIST_HIDDEN_FIELDS = (
    "source",
    "client_channel",
    "department_id",
    "suspected_script",
    "client_ua_class",
    "face_count",
    "face_cosine",
    "face_luma",
    "face_mask_score",
    "face_mask_checked",
    "face_check_skipped",
    "face_enrollment_id",
    "gps_accuracy",
    "distance_meters",
    "ip_address",
)
CAPTAIN_EVENT_SEARCH_HIDDEN = (
    "filter_suspected_script",
    "filter_web_client",
    "filter_unknown_client",
    "group_client_channel",
)

CLIENT_CHANNEL_SELECTION = [
    ("browser", "Browser"),
    ("webview", "In-app webview"),
    ("unknown", "Unknown"),
    ("scripted", "Scripted / direct API"),
    ("kiosk", "Kiosk"),
]


class HrAttendanceEvent(models.Model):
    _name = "hr.attendance.event"
    _description = "Attendance Audit Event"
    _order = "server_time desc, id desc"

    def read(self, fields=None, load="_classic_read"):
        if self.env["hr.employee"]._attendance_punch_photo_mode() == "hidden":
            if fields is not None and EVENT_PHOTO_PREVIEW_FIELDS.intersection(fields):
                raise AccessError(
                    self.env._("You are not allowed to view attendance photos.")
                )
            records = super().read(fields=fields, load=load)
            if fields is None:
                for values in records:
                    for field_name in EVENT_PHOTO_PREVIEW_FIELDS:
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
                {"face_image": "face_image_preview"},
            )
            if view_type == "form":
                arch = employee_model._attendance_hide_captain_fields(
                    arch,
                    hidden_fields=CAPTAIN_EVENT_FORM_HIDDEN_FIELDS,
                )
            else:
                arch = employee_model._attendance_hide_captain_fields(
                    arch,
                    hidden_fields=CAPTAIN_EVENT_LIST_HIDDEN_FIELDS,
                )
        elif view_type == "search":
            arch = employee_model._attendance_hide_captain_search(
                arch, CAPTAIN_EVENT_SEARCH_HIDDEN
            )
        return arch, view

    def get_view(self, view_id=None, view_type="form", **options):
        result = super().get_view(view_id=view_id, view_type=view_type, **options)
        if view_type in ("form", "list"):
            result["arch"] = self.env["hr.employee"]._attendance_captain_disable_open(result["arch"])
        return result

    employee_id = fields.Many2one("hr.employee", string="Employee", index=True, ondelete="set null")
    attendance_id = fields.Many2one("hr.attendance", string="Attendance", index=True, ondelete="set null")
    company_id = fields.Many2one(
        "res.company",
        related="employee_id.company_id",
        store=True,
        index=True,
    )
    event_type = fields.Selection(
        [("check_in", "Check In"), ("check_out", "Check Out")],
        string="Type",
        required=True,
        index=True,
    )
    result = fields.Selection(
        [
            ("success", "Success"),
            ("rejected", "Rejected"),
            ("needs_review", "Needs Review"),
        ],
        string="Result",
        required=True,
        index=True,
    )
    source = fields.Selection(
        [("personal_web", "Personal Web"), ("kiosk", "Kiosk")],
        string="Source",
        required=True,
        default="personal_web",
        index=True,
    )
    request_id = fields.Char(string="Request ID", index=True)
    server_time = fields.Datetime(string="Time", required=True, default=fields.Datetime.now, index=True)
    latitude = fields.Float(string="Latitude", digits=(10, 7))
    longitude = fields.Float(string="Longitude", digits=(10, 7))
    gps_accuracy = fields.Float(string="GPS Accuracy (m)")
    distance_meters = fields.Float(string="Distance (m)")
    face_image = fields.Binary(
        string="Punch Photo",
        attachment=True,
        readonly=True,
        groups=FULL_PHOTO_GROUPS_SPEC,
    )
    face_image_preview = fields.Binary(
        string="Punch Photo Preview",
        compute="_compute_face_image_preview",
        compute_sudo=True,
        attachment=False,
        readonly=True,
        groups=PREVIEW_PHOTO_GROUPS_SPEC,
    )
    face_count = fields.Integer(string="Faces Detected", readonly=True)
    face_cosine = fields.Float(string="Face Cosine", digits=(16, 6), readonly=True)
    face_luma = fields.Float(string="Face Luma", digits=(16, 1), readonly=True)
    face_mask_score = fields.Float(
        string="Mask Probability",
        digits=(16, 6),
        readonly=True,
    )
    face_mask_checked = fields.Boolean(string="Mask Checked", readonly=True)
    face_enrollment_id = fields.Many2one(
        "hr.attendance.face.enrollment",
        string="Face Enrollment Compared",
        readonly=True,
        index=True,
        ondelete="restrict",
    )
    face_check_skipped = fields.Boolean(
        string="Face Check Skipped",
        readonly=True,
        default=False,
        help="No punch photo was compared with an enrolled face. A kiosk punch without a photo is the usual case.",
    )
    location_id = fields.Many2one("hr.attendance.location", string="Workplace", ondelete="set null")
    department_id = fields.Many2one("hr.department", string="Department / Site", ondelete="set null")
    device_id = fields.Many2one("hr.attendance.device", string="Device", ondelete="set null")
    ip_address = fields.Char(string="IP Address")
    client_channel = fields.Selection(
        CLIENT_CHANNEL_SELECTION,
        string="Client Channel",
        default="unknown",
        index=True,
        readonly=True,
        help="How the request reached the API. Detection only; never shown to the employee.",
    )
    client_ua_class = fields.Char(string="Client Type", readonly=True)
    client_signals = fields.Char(string="Client Signals", readonly=True)
    user_agent = fields.Char(string="User Agent", readonly=True)
    suspected_script = fields.Boolean(
        string="Suspected Script",
        compute="_compute_suspected_script",
        store=True,
        readonly=True,
        index=True,
        help="Flagged when the punch looks like a direct API call instead of the attendance portal.",
    )
    failure_reason_code = fields.Selection(
        [
            ("invalid_credentials", "Invalid credentials"),
            ("too_many_attempts", "Too many attempts"),
            ("inactive_employee", "Inactive employee"),
            ("pin_not_set", "PIN not set"),
            ("not_eligible", "Not eligible"),
            ("invalid_session", "Invalid session"),
            ("missing_gps", "Missing GPS"),
            ("missing_photo", "Missing photo"),
            ("no_face", "No face in photo"),
            ("multiple_faces", "Multiple faces in photo"),
            ("face_too_small", "Face too small"),
            ("face_too_close", "Face too close"),
            ("face_tilted", "Face tilted"),
            ("face_turned", "Face turned"),
            ("face_too_dark", "Face too dark"),
            ("face_masked", "Face masked"),
            ("face_mismatch", "Face mismatch"),
            ("face_low_match", "Face match too low"),
            ("face_not_enrolled", "Face not enrolled"),
            ("face_check_unavailable", "Face check unavailable"),
            ("gps_inaccurate", "GPS inaccurate"),
            ("outside_geofence", "Outside geofence"),
            ("no_location_configured", "No workplace configured"),
            ("unknown_location", "Unknown location"),
            ("device_revoked", "Device revoked"),
            ("already_checked_in", "Already checked in"),
            ("not_checked_in", "Not checked in"),
            ("attendance_conflict", "Attendance conflict"),
            ("duplicate_request", "Duplicate request"),
            ("invalid_event_type", "Invalid event type"),
        ],
        string="Reason",
        index=True,
    )
    review_status = fields.Selection(
        [
            ("not_required", "Not Required"),
            ("pending", "Pending"),
            ("reviewed", "Reviewed"),
        ],
        string="Review",
        default="not_required",
        required=True,
        index=True,
    )
    reviewed_by = fields.Many2one("res.users", string="Reviewed By", readonly=True)
    reviewed_at = fields.Datetime(string="Reviewed At", readonly=True)
    review_note = fields.Text(string="Note")

    _REVIEW_WRITE_FIELDS = frozenset({
        "review_status",
        "reviewed_by",
        "reviewed_at",
        "review_note",
    })

    _request_id_uniq = models.Constraint(
        "unique(request_id)",
        "Duplicate attendance request.",
    )

    @api.depends("face_image")
    def _compute_face_image_preview(self):
        for event in self:
            event.face_image_preview = captain_photo_preview(
                event.sudo().face_image
            )

    @api.depends("client_channel")
    def _compute_suspected_script(self):
        for event in self:
            event.suspected_script = event.client_channel == "scripted"

    @api.model
    def _log(self, values):
        values = dict(values)
        values.setdefault("server_time", fields.Datetime.now())
        if values.get("result") == "needs_review":
            values.setdefault("review_status", "pending")
        elif values.get("result") == "success":
            values.setdefault("review_status", "not_required")
        else:
            values.setdefault("review_status", "not_required")
        return self.create(values)

    def write(self, vals):
        """Review fields can be updated. The punch itself cannot be rewritten."""
        if set(vals) - self._REVIEW_WRITE_FIELDS and not (
            self.env.uid == SUPERUSER_ID
            and self.env.context.get("attendance_event_maintenance")
        ):
            raise UserError(self.env._(
                "Attendance events cannot be changed. Only the review fields can be updated."
            ))
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            raise UserError(self.env._("Attendance events cannot be deleted."))
        return super().unlink()

    def action_mark_reviewed(self):
        self.write({
            "review_status": "reviewed",
            "reviewed_by": self.env.uid,
            "reviewed_at": fields.Datetime.now(),
        })
        attendances = self.mapped("attendance_id").filtered("id")
        if attendances:
            attendances.write({"portal_review_status": "reviewed"})
