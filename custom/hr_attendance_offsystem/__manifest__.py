# -*- coding: utf-8 -*-
{
    "name": "HR Attendance Off-System Close",
    "version": "19.0.1.0.0",
    "category": "Human Resources/Attendances",
    "summary": "Captain off-system attendance closing (Chốt công ngoài) and BM02 export",
    "author": "Kien Viet",
    "license": "LGPL-3",
    "depends": [
        "hr_attendance",
        "hr_attendance_portal",
        "hr_employee_kv",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/offsystem_views.xml",
        "views/menu.xml",
    ],
    "installable": True,
    "application": False,
}