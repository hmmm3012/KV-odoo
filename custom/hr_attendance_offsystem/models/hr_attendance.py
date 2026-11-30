# -*- coding: utf-8 -*-

from odoo import fields, models


class HrAttendance(models.Model):
    _inherit = "hr.attendance"

    offsystem_close_id = fields.Many2one(
        "hr.attendance.offsystem.close",
        string="Off-System Close",
        readonly=True,
        copy=False,
        ondelete="set null",
    )

    in_mode = fields.Selection(
        selection_add=[("offsystem_close", "Off-System Close")],
        ondelete={"offsystem_close": "set default"},
    )
    out_mode = fields.Selection(
        selection_add=[("offsystem_close", "Off-System Close")],
        ondelete={"offsystem_close": "set default"},
    )