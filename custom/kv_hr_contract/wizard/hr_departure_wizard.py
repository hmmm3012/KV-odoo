# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrDepartureWizard(models.TransientModel):
    _inherit = "hr.departure.wizard"

    kv_has_contract = fields.Boolean(compute="_compute_kv_has_contract")

    set_date_end = fields.Boolean(
        string="Close contract",
        default=False,
        help="Set the end date on the current employee contract (hr.version).",
    )

    @api.depends("employee_ids", "employee_ids.kv_has_contract")
    def _compute_kv_has_contract(self):
        for wizard in self:
            employees = wizard.employee_ids
            if len(employees) == 1:
                wizard.kv_has_contract = employees.kv_has_contract
            elif employees:
                wizard.kv_has_contract = all(employees.mapped("kv_has_contract"))
            else:
                wizard.kv_has_contract = False

    @staticmethod
    def _employees_from_context(env):
        active_ids = env.context.get("active_ids") or []
        if not active_ids and env.context.get("active_id"):
            active_ids = [env.context["active_id"]]
        return env["hr.employee"].browse(active_ids)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        employees = self._employees_from_context(self.env)
        if employees and not any(employees.mapped("kv_has_contract")):
            res["set_date_end"] = False
        elif employees and any(employees.mapped("kv_has_contract")):
            res.setdefault(
                "set_date_end",
                self.env.user._kv_has_hr_contract_manager_access(),
            )
        return res

    def _kv_departure_employee(self):
        self.ensure_one()
        if self.employee_ids:
            return self.employee_ids[:1]
        return self._employees_from_context(self.env)[:1]

    def _get_employee_departure_date(self):
        employee = self._kv_departure_employee()
        if not employee:
            return self._kv_super_departure_date_fallback()
        version = employee.version_id
        if employee.kv_has_contract and version.contract_date_start and not version.contract_date_end:
            return False
        if version.contract_date_end:
            return version.contract_date_end
        return self._kv_super_departure_date_fallback()

    def _kv_super_departure_date_fallback(self):
        getter = getattr(super(), "_get_employee_departure_date", None)
        if getter:
            return getter()
        return fields.Date.today()

    def action_register_departure(self):
        employees = self.employee_ids or self._employees_from_context(self.env)
        if self.set_date_end:
            for employee in employees.filtered("kv_has_contract"):
                version = employee.version_id
                if version.contract_date_start and self.departure_date < version.contract_date_start:
                    raise UserError(
                        _("Departure date can't be earlier than the contract start date.")
                    )
        saved_set_date_end = self.set_date_end
        if saved_set_date_end and employees and not all(employees.mapped("kv_has_contract")):
            self.set_date_end = False
        action = super().action_register_departure()
        self.set_date_end = saved_set_date_end
        for employee in employees.filtered("kv_has_contract"):
            if saved_set_date_end:
                employee.version_id.sudo().write({"contract_date_end": self.departure_date})
        return action