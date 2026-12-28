# -*- coding: utf-8 -*-

from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    off_schedule_lock_enabled = fields.Boolean(
        related="company_id.off_schedule_lock_enabled",
        readonly=False,
    )
    off_schedule_lock_day = fields.Integer(
        related="company_id.off_schedule_lock_day",
        readonly=False,
    )
    attendance_portal_session_minutes = fields.Integer(
        related="company_id.attendance_portal_session_minutes",
        readonly=False,
    )
    attendance_portal_kiosk_session_minutes = fields.Integer(
        related="company_id.attendance_portal_kiosk_session_minutes",
        readonly=False,
    )
    attendance_portal_pin_max_attempts = fields.Integer(
        related="company_id.attendance_portal_pin_max_attempts",
        readonly=False,
    )
    attendance_portal_pin_window_minutes = fields.Integer(
        related="company_id.attendance_portal_pin_window_minutes",
        readonly=False,
    )
    attendance_portal_ip_max_attempts = fields.Integer(
        related="company_id.attendance_portal_ip_max_attempts",
        readonly=False,
    )
    attendance_portal_missing_gps_policy = fields.Selection(
        related="company_id.attendance_portal_missing_gps_policy",
        readonly=False,
    )
    attendance_portal_gps_inaccurate_policy = fields.Selection(
        related="company_id.attendance_portal_gps_inaccurate_policy",
        readonly=False,
    )
    attendance_portal_outside_geofence_policy = fields.Selection(
        related="company_id.attendance_portal_outside_geofence_policy",
        readonly=False,
    )
    attendance_portal_no_location_policy = fields.Selection(
        related="company_id.attendance_portal_no_location_policy",
        readonly=False,
    )
    attendance_portal_kiosk_require_gps = fields.Boolean(
        related="company_id.attendance_portal_kiosk_require_gps",
        readonly=False,
    )
    attendance_portal_missing_photo_policy = fields.Selection(
        related="company_id.attendance_portal_missing_photo_policy",
        readonly=False,
    )
    attendance_portal_no_face_policy = fields.Selection(
        related="company_id.attendance_portal_no_face_policy",
        readonly=False,
    )
    attendance_portal_face_mismatch_policy = fields.Selection(
        related="company_id.attendance_portal_face_mismatch_policy",
        readonly=False,
    )
    attendance_standard_hours = fields.Float(
        related="company_id.attendance_standard_hours",
        readonly=False,
    )
    attendance_overtime_cap_hours = fields.Float(
        related="company_id.attendance_overtime_cap_hours",
        readonly=False,
    )
    attendance_missing_checkout_hours = fields.Float(
        related="company_id.attendance_missing_checkout_hours",
        readonly=False,
    )
    attendance_captain_edit_days = fields.Integer(
        related="company_id.attendance_captain_edit_days",
        readonly=False,
    )
    attendance_portal_face_not_enrolled_policy = fields.Selection(
        related="company_id.attendance_portal_face_not_enrolled_policy",
        readonly=False,
    )
    attendance_portal_face_dark_check = fields.Boolean(
        related="company_id.attendance_portal_face_dark_check",
        readonly=False,
    )
    attendance_portal_face_min_luma = fields.Float(
        related="company_id.attendance_portal_face_min_luma",
        readonly=False,
    )
    attendance_portal_face_mask_check = fields.Boolean(
        related="company_id.attendance_portal_face_mask_check",
        readonly=False,
    )
    attendance_portal_face_mask_threshold = fields.Float(
        related="company_id.attendance_portal_face_mask_threshold",
        readonly=False,
    )
    attendance_portal_face_cosine_accept = fields.Float(
        related="company_id.attendance_portal_face_cosine_accept",
        readonly=False,
    )
    attendance_portal_face_cosine_review = fields.Float(
        related="company_id.attendance_portal_face_cosine_review",
        readonly=False,
    )
    attendance_google_maps_api_key = fields.Char(
        related="company_id.attendance_google_maps_api_key",
        readonly=False,
    )
