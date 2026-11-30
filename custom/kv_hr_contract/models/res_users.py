# -*- coding: utf-8 -*-

from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def _kv_has_hr_contract_manager_access(self):
        """True when the user may manage contracts (wage, dates, KV numbers, PDF).

        Odoo 19 maps this to ``hr.group_hr_manager`` (Quản trị HR). After
        OpenUpgrade, some users still carry the legacy contract groups only.
        """
        self.ensure_one()
        return (
            self.has_group("hr.group_hr_manager")
            or self.has_group("hr.group_hr_contract_manager")
            or self.has_group("hr_contract.group_hr_contract_manager")
        )