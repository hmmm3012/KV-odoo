# -*- coding: utf-8 -*-
{
    "name": "HR Attendance Portal",
    "version": "19.0.1.3.56",
    "category": "Human Resources/Attendances",
    "summary": "PIN-based attendance portal for employees without Odoo user accounts",
    "description": """
Personal-device and shared-kiosk attendance on Odoo 19 Community.

Employees authenticate with employee code + PIN. Attendance is stored on
the standard hr.attendance model. GPS, workplace geofences, and punch-photo face presence are validated
for personal devices. Punch photos are 1:1 verified against an enrolled face
(YuNet + SFace). The standard kiosk is reused for shared devices and
routed through the same business logic.
    """,
    "author": "Kien Viet",
    "license": "LGPL-3",
    "depends": [
        "hr",
        "hr_attendance",
        "hr_employee_kv",
        "hr_department_access",
        "kv_locale",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "data/face_review_sequence.xml",
        "views/attendance_location_views.xml",
        "views/attendance_device_views.xml",
        "views/attendance_event_views.xml",
        "views/attendance_face_review_views.xml",
        "views/attendance_face_enrollment_views.xml",
        "views/attendance_client_issue_views.xml",
        "views/hr_attendance_views.xml",
        "views/attendance_session_views.xml",
        "views/attendance_cross_site_views.xml",
        "views/attendance_timesheet_views.xml",
        "views/hr_employee_views.xml",
        "views/hr_department_off_views.xml",
        "views/hr_department_views.xml",
        "views/hr_job_views.xml",
        "views/res_config_settings_views.xml",
        "views/attendance_portal_templates.xml",
        "views/attendance_menu_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "hr_attendance_portal/static/src/punch_photo_field.js",
            "hr_attendance_portal/static/src/punch_photo_field.xml",
            "hr_attendance_portal/static/src/punch_photo_field.css",
            "hr_attendance_portal/static/src/attendance_fence_map.js",
            "hr_attendance_portal/static/src/attendance_fence_map.xml",
            "hr_attendance_portal/static/src/attendance_fence_map.css",
            "hr_attendance_portal/static/src/session_mobile_actions.css",
            "hr_attendance_portal/static/src/hour_nudge_field.js",
            "hr_attendance_portal/static/src/hour_nudge_field.xml",
            "hr_attendance_portal/static/src/list_mobile_selectors.js",
            "hr_attendance_portal/static/src/timesheet_shift_stack.js",
            "hr_attendance_portal/static/src/timesheet_preview_field.js",
            "hr_attendance_portal/static/src/timesheet_preview_field.xml",
            "hr_attendance_portal/static/src/timesheet_preview_field.css",
            "hr_attendance_portal/static/src/off_calendar.js",
            "hr_attendance_portal/static/src/off_calendar.xml",
            "hr_attendance_portal/static/src/off_calendar.css",
        ],
    },
    "installable": True,
    "application": False,
    "post_init_hook": "post_init_hook",
}
