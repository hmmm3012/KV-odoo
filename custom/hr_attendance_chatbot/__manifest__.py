# -*- coding: utf-8 -*-
{
    "name": "HR Attendance Chatbot (LiteLLM)",
    "version": "19.0.1.0.0",
    "category": "Human Resources/Attendances",
    "summary": "Floating attendance assistant for captains and HR (LiteLLM, server-side)",
    "description": """
Captain and HR attendance officers get a floating chat in the Odoo backend.
The server calls LiteLLM on the server/network; the browser never sees the API key.

Configure per environment (Settings -> Technical -> System Parameters, or SQL):

- hr_attendance_chatbot.litellm_base_url — URL reachable from the Odoo container
- hr_attendance_chatbot.litellm_model — model name passed to LiteLLM (tool-calling capable)
- hr_attendance_chatbot.litellm_api_key — optional Bearer token (server only)
- hr_attendance_chatbot.retention_days — days to keep chat history (default 90)

Until litellm_model and litellm_base_url are set, the widget stays hidden for everyone.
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
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat.js",
            "hr_attendance_chatbot/static/src/attendance_chat/attendance_chat_service.js",
        ],
    },
    "installable": True,
    "application": False,
}
