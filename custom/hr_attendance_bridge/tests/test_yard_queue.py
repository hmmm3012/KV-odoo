# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError


@tagged("post_install", "-at_install")
class TestAttendanceBridgeYardQueue(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.company.attendance_captain_edit_days = 5
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Queue Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.other_location = cls.env["hr.attendance.location"].create({
            "name": "Other Queue Lot",
            "latitude": 10.83,
            "longitude": 106.63,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.yard = cls.env["hr.department"].create({
            "name": "Queue Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.other_yard = cls.env["hr.department"].create({
            "name": "Other Queue Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.other_location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Queue Employee",
            "emp_code": "KV-QUEUE-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.other_employee = cls.env["hr.employee"].create({
            "name": "Other Queue Employee",
            "emp_code": "KV-QUEUE-002",
            "company_id": cls.company.id,
            "department_id": cls.other_yard.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="yard_queue_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.yard

    def _bridge(self, user=None):
        return self.env["hr.attendance.bridge"].with_user(user or self.captain)

    def _open_shift(self, employee, department, location, hours_ago=3):
        start = fields.Datetime.now() - timedelta(hours=hours_ago)
        return self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "in_location_id": location.id,
        })

    def _closed_shift(self, employee, department, location, hours=8):
        end = fields.Datetime.now() - timedelta(minutes=5)
        start = end - timedelta(hours=hours)
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "out_department_id": department.id,
            "in_location_id": location.id,
            "out_location_id": location.id,
        })
        attendance.with_context(attendance_original_punch=True).write({
            "check_out": end,
        })
        return attendance

    def _today(self, attendance):
        return fields.Date.to_string(self._bridge()._attendance_local_day(attendance))

    def _codes(self, day, filter_name):
        payload = self._bridge().lookup_yard_queue({"date": day, "filter": filter_name})
        return {row["emp_code"] for row in payload["shifts"]}

    def test_missing_checkout_lists_open_shift_for_captain_yard(self):
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=30)
        payload = self._bridge().lookup_yard_queue({
            "date": self._today(shift),
            "filter": "missing_checkout",
        })
        self.assertEqual(payload["yard"], "Queue Yard")
        self.assertEqual(payload["filter"], "missing_checkout")
        codes = [row["emp_code"] for row in payload["shifts"]]
        self.assertIn("KV-QUEUE-001", codes)
        self.assertTrue(payload["shifts"][0]["missing_checkout"])

    def test_people_at_work_need_no_action(self):
        self.company.attendance_missing_checkout_hours = 16.0
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=1)
        # A night shift that is still running the next morning.
        night = self._open_shift(self._worker("KV-QUEUE-021"), self.yard, self.location, hours_ago=14)
        for attendance in shift | night:
            day = self._today(attendance)
            for name in ("needs_action", "missing_checkout"):
                self.assertEqual(self._codes(day, name), set(), name)
        [row] = self._bridge().lookup_yard_queue(
            {"date": self._today(night), "filter": "all", "limit": "1", "offset": "0"}
        )["shifts"]
        self.assertFalse(row["missing_checkout"])

    def test_open_shift_past_the_company_limit_needs_action(self):
        self.company.attendance_missing_checkout_hours = 16.0
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=17)
        for name in ("needs_action", "missing_checkout"):
            self.assertEqual(self._codes(self._today(shift), name), {"KV-QUEUE-001"}, name)

    def _pass_the_limit(self, shift):
        """Put the shift past the limit without running the hourly job."""
        self.assertEqual(shift.exception_code, "none")
        self.company.attendance_missing_checkout_hours = 16.0

    def test_limit_is_read_when_asked(self):
        self.company.attendance_missing_checkout_hours = 18.0
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=17)
        self._pass_the_limit(shift)
        day = self._today(shift)
        for name in ("needs_action", "missing_checkout"):
            self.assertEqual(self._codes(day, name), {"KV-QUEUE-001"}, name)
        [row] = self._bridge().lookup_yard_queue({"date": day, "filter": "all"})["shifts"]
        self.assertEqual((row["missing_checkout"], row["exception_code"]), (True, "missing_checkout"))
        # The answer is the one the job gives, and reading wrote nothing.
        self.assertEqual(shift.exception_code, "none")
        self.env["hr.attendance"]._cron_flag_missing_checkout()
        self.assertEqual(shift.exception_code, "missing_checkout")
        # A longer limit also counts at once.
        self.company.attendance_missing_checkout_hours = 18.0
        self.assertEqual(self._codes(day, "needs_action"), set())
        [row] = self._bridge().lookup_yard_queue({"date": day, "filter": "all"})["shifts"]
        self.assertEqual((row["missing_checkout"], row["exception_code"]), (False, "none"))

    def test_each_company_has_its_own_limit(self):
        company = self.env["res.company"].create({"name": "Queue Other Company"})
        self.company.attendance_missing_checkout_hours = 18.0
        company.attendance_missing_checkout_hours = 16.0
        other = self._worker("KV-QUEUE-031")
        other.company_id = company
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=17)
        self._open_shift(other, self.yard, self.location, hours_ago=17)
        rows = self.env["hr.attendance.bridge"].lookup_yard_queue({
            "yard": "Queue Yard", "date": self._today(shift), "filter": "needs_action",
        })["shifts"]
        self.assertEqual([row["emp_code"] for row in rows], ["KV-QUEUE-031"])

    def test_previous_day_on_request(self):
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=30)
        start_day = self.env["hr.attendance"]._local_day(shift.check_in)
        next_day = fields.Date.to_string(start_day + timedelta(days=1))
        after = fields.Date.to_string(start_day + timedelta(days=2))
        query = {"filter": "needs_action", "include_previous_day": "1"}
        for name in ("needs_action", "missing_checkout"):
            # Without the option the date keeps its meaning for every other caller.
            self.assertEqual(self._codes(next_day, name), set())
            [row] = self._bridge().lookup_yard_queue(
                {**query, "filter": name, "date": next_day}
            )["shifts"]
            self.assertEqual(
                (row["emp_code"], row["work_date"]),
                ("KV-QUEUE-001", fields.Date.to_string(start_day)),
            )
        payload = self._bridge().lookup_yard_queue({**query, "date": next_day})
        self.assertTrue(payload["include_previous_day"])
        self.assertEqual(payload["date"], next_day)
        self.assertEqual(self._bridge().lookup_yard_queue({**query, "date": after})["shifts"], [])
        self.assertEqual(
            self._bridge().lookup_yard_queue(
                {**query, "include_previous_day": "0", "date": next_day}
            )["shifts"],
            [],
        )
        for bad in ({"filter": "all"}, {"filter": "working"}, {"include_previous_day": "x"}):
            with self.assertRaises(BridgeHttpError) as caught:
                self._bridge().lookup_yard_queue({**query, "date": next_day, **bad})
            self.assertEqual(caught.exception.status, 400)

    def test_second_part_of_a_split_shift_counts_from_its_own_start(self):
        self.company.attendance_missing_checkout_hours = 12.0
        now = fields.Datetime.now()
        first = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": now - timedelta(hours=15),
            "check_out": now - timedelta(hours=11),
            "in_department_id": self.yard.id,
            "in_location_id": self.location.id,
        })
        second = self._open_shift(self.employee, self.yard, self.location, hours_ago=5)
        for attendance in first | second:
            self.assertEqual(self._codes(self._today(attendance), "needs_action"), set())

    def test_decided_shift_needs_no_action(self):
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=30)
        self.assertEqual(shift.exception_code, "missing_checkout")
        for state in ("denied", "closed"):
            shift._apply_session_vals({"session_state": state})
            for name in ("needs_action", "missing_checkout"):
                self.assertEqual(self._codes(self._today(shift), name), set(), (state, name))
            [row] = self._bridge().lookup_yard_queue(
                {"date": self._today(shift), "filter": "all"}
            )["shifts"]
            self.assertFalse(row["missing_checkout"], state)

    def test_overtime_pending_lists_pending_captain_shift(self):
        shift = self._closed_shift(self.employee, self.yard, self.location, hours=10)
        shift.invalidate_recordset()
        payload = self._bridge().lookup_yard_queue({
            "yard": "Queue Yard",
            "date": self._today(shift),
            "filter": "overtime_pending",
        })
        if shift.overtime_state == "pending_captain":
            codes = [row["emp_code"] for row in payload["shifts"]]
            self.assertIn("KV-QUEUE-001", codes)
        else:
            self.assertEqual(payload["shifts"], [])

    def test_captain_cannot_read_another_yard(self):
        shift = self._open_shift(self.other_employee, self.other_yard, self.other_location)
        with self.assertRaises(BridgeHttpError) as caught:
            self._bridge().lookup_yard_queue({
                "yard": "Other Queue Yard",
                "date": self._today(shift),
            })
        self.assertEqual(caught.exception.status, 403)

    def test_needs_action_does_not_require_employee_name(self):
        shift = self._open_shift(self.employee, self.yard, self.location, hours_ago=30)
        payload = self._bridge().lookup_yard_queue({
            "yard": "Queue Yard",
            "date": self._today(shift),
            "filter": "needs_action",
        })
        self.assertTrue(payload["shifts"])
        self.assertNotIn("emp_code or name is required.", str(payload))

    def _crowd(self, count):
        employees = self.env["hr.employee"].create([
            {
                "name": f"Crowd {index:03d}",
                "emp_code": f"KV-CROWD-{index:03d}",
                "company_id": self.company.id,
                "department_id": self.yard.id,
            }
            for index in range(count)
        ])
        start = fields.Datetime.now() - timedelta(minutes=10)
        self.env["hr.attendance"].create([
            {
                "employee_id": employee.id,
                "check_in": start,
                "in_department_id": self.yard.id,
                "in_location_id": self.location.id,
            }
            for employee in employees
        ])
        return set(employees.mapped("emp_code"))

    def _working_today(self, **extra):
        today = self.env["hr.attendance"]._local_day(fields.Datetime.now())
        return self._bridge().lookup_yard_queue({
            "date": fields.Date.to_string(today),
            "filter": "working",
            **extra,
        })

    def test_pages_return_every_shift_once(self):
        expected = self._crowd(60)
        one = self._working_today(limit="200")
        self.assertFalse(one["truncated"])
        self.assertIsNone(one["next_offset"])
        self.assertEqual({row["emp_code"] for row in one["shifts"]}, expected)

        seen = []
        offset = 0
        while offset is not None:
            page = self._working_today(limit="25", offset=str(offset))
            self.assertEqual(page["offset"], offset)
            self.assertEqual(page["truncated"], page["next_offset"] is not None)
            seen += [row["emp_code"] for row in page["shifts"]]
            offset = page["next_offset"]
        self.assertEqual(len(seen), 60)
        self.assertEqual(set(seen), expected)

    def test_default_limit_is_unchanged(self):
        self._crowd(30)
        payload = self._working_today()
        self.assertEqual(len(payload["shifts"]), 25)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["next_offset"], 25)

    def test_bad_offset_is_rejected(self):
        for value in ("-1", "abc"):
            with self.assertRaises(BridgeHttpError) as caught:
                self._working_today(offset=value)
            self.assertEqual(caught.exception.status, 400)

    def _worker(self, code):
        return self.env["hr.employee"].create({
            "name": code,
            "emp_code": code,
            "company_id": self.company.id,
            "department_id": self.yard.id,
        })

    def test_working_is_checked_in_and_not_checked_out(self):
        self._open_shift(self.employee, self.yard, self.location)
        # Started up to 20 hours ago, so on the previous day for most run times.
        self._open_shift(self._worker("KV-QUEUE-011"), self.yard, self.location, hours_ago=20)
        self._open_shift(self._worker("KV-QUEUE-012"), self.yard, self.location, hours_ago=30)
        self._closed_shift(self._worker("KV-QUEUE-013"), self.yard, self.location)
        self._open_shift(self.other_employee, self.other_yard, self.other_location)
        payload = self._working_today()
        self.assertEqual(
            {row["emp_code"] for row in payload["shifts"]},
            {"KV-QUEUE-001", "KV-QUEUE-011"},
        )

    def test_working_on_a_past_day_reads_that_day_only(self):
        self._open_shift(self.employee, self.yard, self.location, hours_ago=0)
        shift = self._open_shift(self._worker("KV-QUEUE-014"), self.yard, self.location, hours_ago=72)
        payload = self._bridge().lookup_yard_queue({
            "date": self._today(shift),
            "filter": "working",
        })
        self.assertEqual([row["emp_code"] for row in payload["shifts"]], ["KV-QUEUE-014"])
