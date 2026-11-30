# -*- coding: utf-8 -*-
"""Ensure HR Administrators inherit legacy contract-manager groups when present.

On OpenUpgrade 18→19 the Contracts app groups may survive as
``hr.group_hr_contract_manager`` or ``hr_contract.group_hr_contract_manager``.
Odoo 19 contract fields use ``hr.group_hr_manager``; this hook links the legacy
groups so Quản trị HR users keep full contract ACLs without a separate tick box.
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    hr_manager = env.ref("hr.group_hr_manager", raise_if_not_found=False)
    if not hr_manager:
        return
    to_link = []
    for xmlid in ("hr.group_hr_contract_manager", "hr_contract.group_hr_contract_manager"):
        group = env.ref(xmlid, raise_if_not_found=False)
        if group:
            to_link.append((4, group.id))
    if to_link:
        hr_manager.write({"implied_ids": to_link})