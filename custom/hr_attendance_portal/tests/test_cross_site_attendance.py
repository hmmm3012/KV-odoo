# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import AttendancePortalMixin


@tagged("post_install", "-at_install")
class TestCrossSiteAttendance(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 8.0
        cls.lot_a = cls.department
        cls.lot_a.timesheet_home_and_punch = False
        cls.lot_a.timesheet_by_employee_department = False
        cls.location_b = cls.env["hr.attendance.location"].create({
            "name": "Lot B Gate",
            "latitude": 10.83,
            "longitude": 106.64,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.lot_b = cls.env["hr.department"].create({
            "name": "Lot B",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location_b.id,
        })
        cls.captain_a = new_test_user(
            cls.env,
            login="captain_lot_a",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain_a.hr_authorized_department_ids = cls.lot_a
        cls.captain_a.tz = "Asia/Ho_Chi_Minh"
        cls.captain_b = new_test_user(
            cls.env,
            login="captain_lot_b",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain_b.hr_authorized_department_ids = cls.lot_b
        cls.captain_b.tz = "Asia/Ho_Chi_Minh"
        cls.officer = new_test_user(
            cls.env,
            login="cross_site_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )

    def _cross_site_shift(self, hours=8):
        end = fields.Datetime.now()
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
            "in_department_id": self.lot_a.id,
            "in_location_id": self.lot_a.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": self.lot_b.id,
            "out_location_id": self.location_b.id,
        })
        return attendance

    def test_cross_site_flags_and_validating_lot(self):
        attendance = self._cross_site_shift()
        self.assertTrue(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_a)

    def _employee_day_hours(self, wizard, employee):
        payload = wizard._prepare_timesheet()
        for section in (
            payload["official_day"],
            payload["official_night"],
            payload["mobile_day"],
            payload["mobile_night"],
            payload["support_day"],
            payload["support_night"],
        ):
            for row in section:
                if row["employee"].id == employee.id:
                    return sum(row["days"])
        return 0.0

    def test_timesheet_follows_validating_lot_after_hr_transfer(self):
        attendance = self._cross_site_shift(hours=8)
        # Use the timesheet user's environment so date_from matches _timesheet_date.
        captain_env = self.env(user=self.captain_a)
        day = fields.Datetime.context_timestamp(
            captain_env.user,
            attendance.check_in,
        ).date()
        lot_a_ids = {self.lot_a.id}
        lot_b_ids = {self.lot_b.id}
        location_a_ids = {self.lot_a.attendance_location_id.id}
        location_b_ids = {self.lot_b.attendance_location_id.id}
        Timesheet = self.env["hr.attendance.timesheet.wizard"]

        self.assertTrue(
            Timesheet._matches_site(attendance, lot_a_ids, location_a_ids)
        )
        self.assertFalse(
            Timesheet._matches_site(attendance, lot_b_ids, location_b_ids)
        )

        wizard_a = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain_a).create({
            "department_id": self.lot_a.id,
            "date_from": day,
            "date_to": day,
        })
        wizard_b = self.env["hr.attendance.timesheet.wizard"].with_user(self.captain_b).create({
            "department_id": self.lot_b.id,
            "date_from": day,
            "date_to": day,
        })
        self.assertEqual(self._employee_day_hours(wizard_a, self.employee), 8.0)
        self.assertEqual(self._employee_day_hours(wizard_b, self.employee), 0.0)

        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.lot_b,
            "Payroll at checkout lot",
        )
        attendance.invalidate_recordset()
        # The wizards were read before the transfer; a real request starts with
        # a fresh env cache.
        wizard_a.env.invalidate_all()
        wizard_b.env.invalidate_all()

        self.assertFalse(
            Timesheet._matches_site(attendance, lot_a_ids, location_a_ids)
        )
        self.assertTrue(
            Timesheet._matches_site(attendance, lot_b_ids, location_b_ids)
        )
        self.assertEqual(self._employee_day_hours(wizard_a, self.employee), 0.0)
        self.assertEqual(self._employee_day_hours(wizard_b, self.employee), 8.0)

    def test_captain_a_can_deny_mirror_captain_b_cannot(self):
        attendance = self._cross_site_shift()
        captain_a_view = attendance.with_user(self.captain_a)
        captain_b_view = attendance.with_user(self.captain_b)
        self.assertTrue(captain_a_view.can_decide_session)
        self.assertEqual(captain_a_view.captain_visibility_role, "owner")
        self.assertFalse(captain_b_view.can_decide_session)
        self.assertEqual(captain_b_view.captain_visibility_role, "mirror")
        captain_a_view.action_deny_session("test deny")
        with self.assertRaises(AccessError):
            attendance.with_user(self.captain_b).action_deny_session("blocked")

    def test_hr_transfers_validating_lot_with_audit(self):
        attendance = self._cross_site_shift()
        attendance.with_user(self.officer).action_hr_transfer_validating_department(
            self.lot_b,
            "GPS dispute",
        )
        self.assertEqual(attendance.validating_department_id, self.lot_b)
        self.assertEqual(attendance.validating_department_manual_id, self.lot_b)
        decision = attendance.hour_decision_ids.filtered(
            lambda item: item.decision_type == "transfer_validating"
        )
        self.assertTrue(decision)
        self.assertEqual(decision.validating_department_before_id, self.lot_a)
        self.assertEqual(decision.validating_department_after_id, self.lot_b)
        captain_b_view = attendance.with_user(self.captain_b)
        self.assertTrue(captain_b_view.can_decide_session)
        captain_a_view = attendance.with_user(self.captain_a)
        self.assertFalse(captain_a_view.can_decide_session)

    def test_hr_transfers_regular_shift_to_another_lot(self):
        self.employee.attendance_manager_id = self.officer
        end = fields.Datetime.now()
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": end - timedelta(hours=8),
            "in_department_id": self.lot_a.id,
            "in_location_id": self.lot_a.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": self.lot_a.id,
            "out_location_id": self.lot_a.attendance_location_id.id,
        })
        self.assertFalse(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_a)
        day = fields.Datetime.context_timestamp(self.officer, attendance.check_in).date()
        cell = self.env["hr.attendance.timesheet.wizard"].with_user(self.officer).create({
            "department_id": self.lot_a.id,
            "date_from": day,
            "date_to": day,
        }).get_hour_cell(self.employee.id, day)
        labels = [item["label"] for turn in cell["turns"] for item in turn["actions"]]
        self.assertIn("Chuyển quyền bãi chủ", labels)

        action = attendance.with_user(self.officer).action_open_transfer_validating_wizard()
        self.assertEqual(action["res_model"], "hr.attendance.validating.transfer.wizard")
        wizard = self.env["hr.attendance.validating.transfer.wizard"].with_user(
            self.officer
        ).with_context(**action["context"]).create({
            "attendance_id": attendance.id,
            "department_id": self.lot_b.id,
            "reason": "HR chọn bãi khác cho ca này",
        })
        self.assertIn(self.lot_b, wizard.candidate_department_ids)
        wizard.action_apply()
        attendance.invalidate_recordset()
        self.assertFalse(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_b)
        self.assertEqual(attendance.validating_department_manual_id, self.lot_b)
        decision = attendance.hour_decision_ids.filtered(
            lambda item: item.decision_type == "transfer_validating"
        )
        self.assertTrue(decision)
        self.assertEqual(decision.validating_department_before_id, self.lot_a)
        self.assertEqual(decision.validating_department_after_id, self.lot_b)

        from lxml import etree
        arch = self.env["hr.attendance"].with_user(self.officer).get_view(
            self.env.ref("hr_attendance_portal.view_hr_attendance_form_portal").id,
            "form",
        )["arch"]
        tree = etree.fromstring(arch.encode())
        buttons = tree.xpath("//button[@name='action_open_transfer_validating_wizard']")
        self.assertTrue(buttons)
        for button in buttons:
            self.assertNotIn("is_cross_site", button.get("invisible", ""))

        with self.assertRaises(AccessError):
            attendance.with_user(self.captain_a).action_open_transfer_validating_wizard()

    def _queue_domain(self):
        action = self.env.ref("hr_attendance_portal.action_site_captain_session")
        return safe_eval(action.domain)

    def _closed_shift(self, employee, lot, hours, end):
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": end - timedelta(hours=hours),
            "in_department_id": lot.id,
            "in_location_id": lot.attendance_location_id.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": lot.id,
            "out_location_id": lot.attendance_location_id.id,
        })
        return attendance

    def test_captain_queue_hides_shifts_validated_on_another_lot(self):
        """Ca cần xử lý lists only lots this captain can decide.

        A visitor who punches at lot A but is validated at lot B stays readable
        (the punch was here) and must not enter overtime or hour-adjustment
        batches. One foreign row used to abort the whole selection.
        """
        self.company.attendance_standard_hours = 8.0
        self.company.attendance_overtime_cap_hours = 4.0
        self.company.attendance_missing_checkout_hours = 12.0
        self.lot_b.timesheet_by_employee_department = True
        visitor = self.env["hr.employee"].create({
            "name": "Visitor From Lot B",
            "emp_code": "KV91001",
            "company_id": self.company.id,
            "department_id": self.lot_b.id,
        })
        now = fields.Datetime.now()
        own_ot = self._closed_shift(self.employee, self.lot_a, 11, now)
        foreign_ot = self._closed_shift(visitor, self.lot_a, 11, now)
        earlier = own_ot.check_in - timedelta(minutes=1)
        own_hours = self._closed_shift(self.employee, self.lot_a, 15, earlier)
        foreign_hours = self._closed_shift(visitor, self.lot_a, 15, earlier)

        self.assertEqual(own_ot.validating_department_id, self.lot_a)
        self.assertEqual(own_ot.overtime_state, "pending_captain")
        self.assertEqual(foreign_ot.validating_department_id, self.lot_b)
        self.assertEqual(foreign_ot.overtime_state, "pending_captain")
        self.assertEqual(own_hours.exception_code, "missing_checkout")
        self.assertEqual(foreign_hours.validating_department_id, self.lot_b)
        self.assertEqual(foreign_hours.exception_code, "missing_checkout")

        with self.assertRaises(AccessError):
            self.lot_b.with_user(self.captain_a).read(["display_name"])
        foreign_ot.with_user(self.captain_a).check_access("read")

        domain = self._queue_domain()
        watched = [own_ot.id, foreign_ot.id, own_hours.id, foreign_hours.id]
        queue_a = self.env["hr.attendance"].with_user(self.captain_a).search(
            domain + [("id", "in", watched)]
        )
        self.assertEqual(set(queue_a.ids), {own_ot.id, own_hours.id})
        queue_b = self.env["hr.attendance"].with_user(self.captain_b).search(
            domain + [("id", "in", watched)]
        )
        self.assertEqual(set(queue_b.ids), {foreign_ot.id, foreign_hours.id})
        # Core officer rules only show employees this user manages. The lot
        # filter itself must not hide the other rows from HR.
        (self.employee | visitor).attendance_manager_id = self.officer
        queue_hr = self.env["hr.attendance"].with_user(self.officer).search(
            domain + [("id", "in", watched)]
        )
        self.assertEqual(set(queue_hr.ids), set(watched))

        overtime = (own_ot | foreign_ot).with_user(self.captain_a).action_open_bulk_overtime_wizard()
        self.assertEqual(overtime["context"]["default_attendance_ids"][0][2], [own_ot.id])
        correction = (own_hours | foreign_hours).with_user(self.captain_a).action_open_bulk_correction_wizard()
        kept_hours = [line[2]["attendance_id"] for line in correction["context"]["default_line_ids"]]
        self.assertEqual(kept_hours, [own_hours.id])
        with self.assertRaises(UserError) as blocked:
            foreign_ot.with_user(self.captain_a).action_open_bulk_overtime_wizard()
        self.assertNotIsInstance(blocked.exception, AccessError)
        self.assertIn("waiting for overtime", str(blocked.exception))

        with self.assertRaises(AccessError) as caught:
            foreign_ot.with_user(self.captain_a)._check_session_decidable()
        message = str(caught.exception)
        self.assertIn(self.lot_b.name, message)
        self.assertIn("view it only", message)

    def test_write_out_department_recomputes_cross_site(self):
        end = fields.Datetime.now()
        start = end - timedelta(hours=4)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": start,
            "in_department_id": self.lot_a.id,
        })
        self.assertFalse(attendance.is_cross_site)
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
            "out_department_id": self.lot_b.id,
        })
        self.assertTrue(attendance.is_cross_site)
        self.assertEqual(attendance.validating_department_id, self.lot_a)