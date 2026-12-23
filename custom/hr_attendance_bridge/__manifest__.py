# -*- coding: utf-8 -*-
{
    "name": "HR Attendance Bridge",
    "version": "19.0.1.12.0",
    "category": "Human Resources/Attendances",
    "summary": "HTTP bridge for the Odoo attendance agent (Bearer JWT, proposals on Odoo)",
    "description": """
HTTP JSON bridge used by the external odoo-agent process.

Authentication is a Bearer HS256 JWT. The bridge reads odoo_uid from the
token and runs with_user(odoo_uid). There is no session cookie auth and the
module never calls LiteLLM. One route, POST /platform/users/lookup, takes a
separate Platform token instead and only lists internal users.

Configure the signing secret in the environment variable
ODOO_AGENT_TOKEN_SECRET, or in the system parameter
hr_attendance_bridge.jwt_secret (the environment variable wins).
""",
    "author": "Kien Viet",
    "license": "LGPL-3",
    "depends": [
        "hr_attendance_portal",
        "hr_attendance_offsystem",
        "hr_attendance_kpi",
        "kv_hr_contract",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
    ],
    "installable": True,
    "application": False,
}
