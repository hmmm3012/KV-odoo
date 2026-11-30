# -*- coding: utf-8 -*-

from odoo import api, models, tools


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    @tools.ormcache("frozenset(self.env.user._get_group_ids())", "debug")
    def _visible_menu_ids(self, debug=False):
        visible = set(super()._visible_menu_ids(debug=debug))
        if self.env.user._is_attendance_captain_only():
            menu = self.env.ref(
                "hr_attendance_offsystem.menu_hr_offsystem_hub",
                raise_if_not_found=False,
            )
            if menu:
                visible.add(menu.id)
        return frozenset(visible)