# -*- coding: utf-8 -*-

from odoo import models


# Shifts a captain already acted on (per-user domain in XML). HR officers need
# company-wide supervision with the same list view.
_HR_OVERTIME_APPROVED_SUPERVISION_DOMAIN = [
    "|",
    "|",
    "|",
    "|",
    "|",
    ("overtime_state", "in", ("captain_reviewed", "captain_rejected", "hr_discrepancy")),
    ("session_state", "=", "denied"),
    ("session_state", "=", "closed"),
    ("session_state", "=", "corrected"),
    ("correction_ids.state", "in", ("approved", "rejected")),
]


class IrActionsActWindow(models.Model):
    _inherit = "ir.actions.act_window"

    def _get_action_dict(self):
        result = super()._get_action_dict()
        approved = self.env.ref(
            "hr_attendance_portal.action_hr_overtime_approved",
            raise_if_not_found=False,
        )
        if (
            approved
            and self.id == approved.id
            and self.env.user._is_attendance_hr_menu()
        ):
            result["domain"] = list(_HR_OVERTIME_APPROVED_SUPERVISION_DOMAIN)
        return result