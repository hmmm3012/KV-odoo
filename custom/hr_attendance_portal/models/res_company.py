# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .face_pipeline import (
    COSINE_ACCEPT_DEFAULT,
    COSINE_REVIEW_DEFAULT,
    MIN_FACE_LUMA_DEFAULT,
    MASK_THRESHOLD_DEFAULT,
)


class ResCompany(models.Model):
    _inherit = "res.company"

    off_schedule_lock_enabled = fields.Boolean(
        "Chốt lịch OFF",
        default=True,
        help="Bật: đội trưởng chỉ được sửa lịch OFF của một tháng đến hết ngày trước ngày chốt của tháng trước. "
        "Tắt: không chặn ngày chốt, đội trưởng được sửa lịch OFF mọi tháng.",
    )
    off_schedule_lock_day = fields.Integer(
        "Ngày chốt lịch OFF",
        default=27,
        help="Đội trưởng sửa được lịch OFF của một tháng đến hết ngày trước ngày này của tháng trước. "
        "Từ ngày này trở đi chỉ nhân sự được sửa.",
    )

    @api.constrains("off_schedule_lock_day")
    def _check_off_schedule_lock_day(self):
        for company in self:
            if not 1 <= company.off_schedule_lock_day <= 28:
                raise ValidationError(self.env._("Ngày chốt lịch OFF phải từ 1 đến 28."))

    attendance_portal_session_minutes = fields.Integer(
        default=720,
        help="Personal-device attendance session lifetime in minutes.",
    )
    attendance_portal_kiosk_session_minutes = fields.Integer(
        default=2,
        help="Shared-kiosk attendance session lifetime in minutes. Sessions are revoked after each transaction.",
    )
    attendance_portal_pin_max_attempts = fields.Integer(default=5)
    attendance_portal_pin_window_minutes = fields.Integer(default=15)
    attendance_portal_ip_max_attempts = fields.Integer(default=30)
    attendance_portal_missing_gps_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="reject",
        required=True,
    )
    attendance_portal_gps_inaccurate_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
    )
    attendance_portal_outside_geofence_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
    )
    attendance_portal_no_location_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
    )
    attendance_portal_kiosk_require_gps = fields.Boolean(
        default=False,
        help="If enabled, kiosk check-in/out without GPS is handled by the missing-GPS policy.",
    )
    attendance_portal_missing_photo_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="reject",
        required=True,
        help="Personal devices capture a still for HR audit. Kiosk punches do not require a photo.",
    )
    attendance_portal_no_face_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
        help="Unused for live punches: quality failures always recapture. Kept for existing databases.",
    )
    attendance_portal_face_mismatch_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
        help="Mid cosine (about 30-45%) always needs HR verification and still records the punch. Below 30% always recaptures.",
    )
    attendance_standard_hours = fields.Float(
        default=8.0,
        help="Recognized regular hours per local day (Asia/Ho_Chi_Minh). Hours on separate shifts are added together. Time beyond this is an overtime candidate, not payroll overtime.",
    )
    attendance_overtime_cap_hours = fields.Float(
        default=4.0,
        help="Maximum overtime a captain may approve for one session.",
    )
    attendance_missing_checkout_hours = fields.Float(
        default=12.0,
        help="Flag a session that is still open after this many hours. No checkout is invented.",
    )
    attendance_captain_edit_days = fields.Integer(
        string="Captain edit window (days)",
        default=3,
        help="Captains can approve or adjust shifts starting today and this many previous days. "
        "Older shifts are read-only for captains; HR attendance officers are not limited.",
    )

    @api.constrains("attendance_captain_edit_days")
    def _check_attendance_captain_edit_days(self):
        for company in self:
            if not 0 <= company.attendance_captain_edit_days <= 365:
                raise ValidationError(
                    self.env._("Captain edit window must be between 0 and 365 days.")
                )
    attendance_google_maps_api_key = fields.Char(
        string="Google Maps API key",
        help="Maps JavaScript API key used to draw a workplace fence. Restrict the key to this Odoo site.",
    )
    attendance_portal_face_not_enrolled_policy = fields.Selection(
        [("reject", "Reject"), ("needs_review", "Needs Review")],
        default="needs_review",
        required=True,
        help="When the employee has no enrolled face vector. Needs Review still records the punch.",
    )
    attendance_portal_face_dark_check = fields.Boolean(
        default=True,
        help="Reject punches and enrollment photos when the face is too dark. "
        "Turn off to skip the light check entirely.",
    )
    attendance_portal_face_min_luma = fields.Float(
        default=MIN_FACE_LUMA_DEFAULT,
        digits=(16, 1),
        help="Minimum median luminance (0-255) of the face area. Lower values accept dimmer photos; "
        "45 is a conservative starting point.",
    )
    attendance_portal_face_mask_check = fields.Boolean(
        default=True,
        help="Reject punches and enrollment photos when a face mask is detected. "
        "Turn off to skip the mask classifier entirely.",
    )
    attendance_portal_face_mask_threshold = fields.Float(
        default=MASK_THRESHOLD_DEFAULT,
        digits=(5, 4),
        help="Mask probability from the ONNX classifier at or above which the photo is rejected. "
        "0.80 means high confidence; lower values reject more aggressively.",
    )
    attendance_portal_face_cosine_accept = fields.Float(
        default=COSINE_ACCEPT_DEFAULT,
        digits=(5, 4),
        help="Cosine similarity at or above which a punch is accepted without HR review. "
        "Default 0.45 (45%).",
    )
    attendance_portal_face_cosine_review = fields.Float(
        default=COSINE_REVIEW_DEFAULT,
        digits=(5, 4),
        help="Cosine similarity below which the employee must retake the photo. "
        "Between review and accept, HR must verify the punch. "
        "Default 0.30 (30%); set 0.40 to retake below 40%.",
    )

    @api.constrains("attendance_portal_face_min_luma")
    def _check_attendance_portal_face_min_luma(self):
        for company in self:
            if not 0 <= company.attendance_portal_face_min_luma <= 255:
                raise ValidationError(self.env._(
                    "Ngưỡng sáng tối thiểu phải từ 0 đến 255.",
                ))

    @api.constrains(
        "attendance_portal_face_cosine_accept",
        "attendance_portal_face_cosine_review",
    )
    def _check_attendance_portal_face_cosine_thresholds(self):
        for company in self:
            accept = company.attendance_portal_face_cosine_accept
            review = company.attendance_portal_face_cosine_review
            if not (0 < review < accept <= 1):
                raise ValidationError(self.env._(
                    "Ngưỡng độ khớp khuôn mặt phải thỏa mãn: 0 < ngưỡng chụp lại < ngưỡng chấp nhận ≤ 1.",
                ))

    @api.constrains("attendance_portal_face_mask_threshold")
    def _check_attendance_portal_face_mask_threshold(self):
        for company in self:
            if not 0 < company.attendance_portal_face_mask_threshold <= 1:
                raise ValidationError(self.env._(
                    "Ngưỡng khẩu trang phải lớn hơn 0 và không quá 1.",
                ))

    def _attendance_face_gate_config(self):
        """Thresholds passed to the face pipeline, or None to disable a check."""
        self.ensure_one()
        return {
            "min_luma": (
                self.attendance_portal_face_min_luma
                if self.attendance_portal_face_dark_check
                else None
            ),
            "mask_threshold": (
                (self.attendance_portal_face_mask_threshold or MASK_THRESHOLD_DEFAULT)
                if self.attendance_portal_face_mask_check
                else None
            ),
            "cosine_accept": (
                self.attendance_portal_face_cosine_accept or COSINE_ACCEPT_DEFAULT
            ),
            "cosine_review": (
                self.attendance_portal_face_cosine_review or COSINE_REVIEW_DEFAULT
            ),
        }
