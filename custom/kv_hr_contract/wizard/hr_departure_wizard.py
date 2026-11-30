# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrDepartureWizard(models.TransientModel):
    _inherit = "hr.departure.wizard"

    kv_has_contract = fields.Boolean(
        related="employee_id.kv_has_contract",
        readonly=True,
    )
    set_date_end = fields.Boolean(
        string="Close contract",
        default=False,
        help="Set the end date on the current employee contract (hr.version).",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        employee = self.env["hr.employee"].browse(self.env.context.get("active_id"))
        if employee and not employee.kv_has_contract:
            res["set_date_end"] = False
        elif employee and employee.kv_has_contract:
            res.setdefault(
                "set_date_end",
                self.env.user._kv_has_hr_contract_manager_access(),
            )
        return res

    def _get_employee_departure_date(self):
        employee = self.env["hr.employee"].browse(self.env.context["active_id"])
        version = employee.version_id
        if employee.kv_has_contract and version.contract_date_start and not version.contract_date_end:
            return False
        if version.contract_date_end:
            return version.contract_date_end
        return super()._get_employee_departure_date()

    def action_register_departure(self):
        employee = self.employee_id
        version = employee.version_id
        if self.set_date_end and employee.kv_has_contract:
            if version.contract_date_start and self.departure_date < version.contract_date_start:
                raise UserError(
                    _("Departure date can't be earlier than the contract start date.")
                )
        super().action_register_departure()
        if self.set_date_end and employee.kv_has_contract:
            version.sudo().write({"contract_date_end": self.departure_date})
        return True