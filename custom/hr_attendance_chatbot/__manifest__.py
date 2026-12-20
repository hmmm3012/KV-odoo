# -*- coding: utf-8 -*-
{
    "name": "HR Attendance Chatbot (Platform)",
    "version": "19.0.1.1.2",
    "category": "Human Resources/Attendances",
    "summary": "Floating attendance assistant for captains and HR (Platform channel, server-side)",
    "description": """
Captain and HR attendance officers get a floating chat in the Odoo backend.
The Odoo server calls the Platform channel route on the server/network; the browser
never sees the channel secret or the platform URL.

Configure per environment (Settings -> Technical -> System Parameters, or SQL):

- hr_attendance_chatbot.platform_base_url — Platform route base URL reachable from the Odoo container
- hr_attendance_chatbot.platform_channel_secret — shared channel secret (server only)
- hr_attendance_chatbot.retention_days — days to keep chat history (default 90)

The same values can come from ODOO_PLATFORM_BASE_URL and ODOO_WEB_CHANNEL_SECRET in the
Odoo process environment. Until the platform URL and channel secret are set, the widget
stays hidden for everyone.
""",
    "author": "Kien Viet",
    "license": "LGPL-3",
    "depends": [
        "hr_attendance_portal",
        "web",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/ir_config_parameter.xml",
        "data/ir_cron.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat.scss",
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat.xml",
            "hr_attendance_chatbot/static/src/attendance_chat/markdown.js",
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat.js",
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat_service.js",
        ],
    },
    "installable": True,
    "application": False,
}
