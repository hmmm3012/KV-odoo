{
    "name": "KV HR Contract",
    "version": "19.0.1.2.8",
    "license": "LGPL-3",
    "description": "A Custom Module for HR Contracts (Odoo 19: contracts live on hr.version)",
    "summary": "A Custom Module for HR Contracts",
    "category": "Human Resources",
    # Odoo 19: contracts live on hr.version; hr_contract still supplies departure
    # wizard set_date_end UI — inherit it instead of duplicating in info group.
    "depends": ["hr", "hr_contract"],
    "author": "Hoang Minh",
    "data": [
        "views/kv_hr_contract_views.xml",
        "views/kv_hr_contract_hub_views.xml",
        "views/kv_hr_departure_wizard_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
