{
    "name": "KV HR Contract",
    "version": "19.0.1.2.14",
    "license": "LGPL-3",
    "description": "A Custom Module for HR Contracts (Odoo 19: contracts live on hr.version)",
    "summary": "A Custom Module for HR Contracts",
    "category": "Human Resources",
    # Odoo 19: contracts live on hr.version (no separate hr_contract on KV stacks).
    "depends": ["hr", "kv_locale"],
    "author": "Hoang Minh",
    "data": [
        "views/kv_hr_contract_views.xml",
        "views/kv_hr_contract_hub_views.xml",
        "views/kv_hr_departure_wizard_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
    "assets": {
        "web.assets_backend": [
            "kv_hr_contract/static/src/employee_form_payroll_tab.js",
        ],
    },
}
