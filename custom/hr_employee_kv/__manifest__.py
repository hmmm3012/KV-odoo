# -*- coding: utf-8 -*-
{
    "name": "HR Employee Kien Viet",
    "version": "19.0.1.4.10",
    "summary": "Adds custom fields to Employees",
    "author": "Kien Viet",
    "depends": ["hr", "mail", "calendar", "hr_homeworking", "kv_locale"],
    "data": [
        "security/ir.model.access.csv",
        "data/hr_employee_sequence.xml",
        "data/intro_letter_cleanup.xml",
        "views/res_company_views.xml",
        "views/intro_letter_wizard_views.xml",
        "views/badge_wizard_views.xml",
        "views/hr_employee_views.xml",
        "views/hide_unused_menus.xml",
    ],
    "assets": {
        "web.assets_unit_tests": [
            "hr_employee_kv/static/tests/id_card_autofill_dates.test.js",
        ],
        "web.assets_backend": [
            "hr_employee_kv/static/src/employee_thumbs.css",
            "hr_employee_kv/static/src/id_card_autofill.js",
            "hr_employee_kv/static/src/id_card_autofill.xml",
            "hr_employee_kv/static/src/versions_timeline_patch.js",
            "hr_employee_kv/static/src/versions_timeline_patch.xml",
        ],
    },
    "external_dependencies": {
        "python": ["PIL", "reportlab", "pdfrw"],
    },
    "license": "LGPL-3",
    "installable": True,
    "application": False,
}
