# -*- coding: utf-8 -*-
"""Employee archive must not hit portal raw-punch protection on open check-ins."""

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEmployeeArchiveAttendance(TransactionCase):
    def test_archive_closes_open_punch_before_stock_hr_attendance(self):
        employee = self.env["hr.employee"].create({
            "name": "KV Archive Open Punch",
            "emp_code": "KV-ARCH-099",
            "pin": "99099",
        })
        check_in = fields.Datetime.now() - timedelta(hours=2)
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": check_in,
        })
        employee.with_context(no_wizard=True).action_archive()
        self.assertFalse(employee.active)
        self.assertTrue(attendance.check_out)
        self.assertGreater(attendance.check_out, attendance.check_in)

    def test_archive_without_open_punch_succeeds(self):
        employee = self.env["hr.employee"].create({
            "name": "KV Archive No Punch",
            "emp_code": "KV-ARCH-098",
            "pin": "98098",
        })
        employee.with_context(no_wizard=True).action_archive()
        self.assertFalse(employee.active)