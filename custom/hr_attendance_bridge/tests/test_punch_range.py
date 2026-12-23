# -*- coding: utf-8 -*-

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta

from odoo.tests.common import HttpCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    ICP_JWT_SECRET,
    BridgeHttpError,
)


@tagged("post_install", "-at_install")
class TestAttendanceBridgePunchRange(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.yard = cls._lot("Range Lot", 10.8231)
        cls.other_yard = cls._lot("Other Range Lot", 10.83)
        cls.employee = cls._person("Range Employee", "KV-RNG-001", cls.yard)
        cls.absent = cls._person("Range Absent", "KV-RNG-002", cls.yard)
        cls.visitor = cls._person("Range Visitor", "KV-RNG-003", cls.other_yard)
        cls.outsider = cls._person("Range Outsider", "KV-RNG-004", cls.other_yard)
        cls.captain = new_test_user(
            cls.env,
            login="punch_range_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.yard
        cls.officer = new_test_user(
            cls.env,
            login="punch_range_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.manager = new_test_user(
            cls.env,
            login="punch_range_manager",
            groups="hr_attendance.group_hr_attendance_manager,hr.group_hr_user",
        )

    @classmethod
    def _lot(cls, name, latitude):
        location = cls.env["hr.attendance.location"].create({
            "name": f"{name} Gate",
            "latitude": latitude,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        return cls.env["hr.department"].create({
            "name": name,
            "company_id": cls.company.id,
            "attendance_location_id": location.id,
        })

    @classmethod
    def _person(cls, name, code, department):
        return cls.env["hr.employee"].create({
            "name": name,
            "emp_code": code,
            "company_id": cls.company.id,
            "department_id": department.id,
        })

    def _shift(self, employee, local_start, hours, department):
        """Create a shift from Vietnam local time; hours=None keeps it open."""
        start = datetime.strptime(local_start, "%Y-%m-%d %H:%M") - timedelta(hours=7)
        attendance = self.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": start,
            "in_department_id": department.id,
            "in_location_id": department.attendance_location_id.id,
        })
        if hours is not None:
            attendance.with_context(attendance_original_punch=True).write({
                "check_out": start + timedelta(hours=hours),
                "out_mode": "personal_web",
            })
        return attendance

    def _read(self, user=None, **args):
        args = {"date_from": "2026-09-01", "date_to": "2026-09-30", **args}
        return self.env["hr.attendance.bridge"].with_user(
            user or self.captain
        ).lookup_punch_range(args)

    def _by_code(self, payload):
        codes = {row["employee_id"]: row["emp_code"] for row in payload["people"]}
        shifts = {}
        for shift in payload["shifts"]:
            shifts.setdefault(codes[shift["employee_id"]], []).append(shift)
        return {row["emp_code"]: row for row in payload["people"]}, shifts

    def test_lot_range_returns_local_times_roster_and_visitors(self):
        self._shift(self.employee, "2026-09-01 07:12", 11.5, self.yard)
        self._shift(self.employee, "2026-09-02 19:00", 12, self.yard)
        self._shift(self.visitor, "2026-09-03 13:00", 6, self.yard)
        self._shift(self.outsider, "2026-09-03 07:00", 12, self.other_yard)
        payload = self._read(yard="Range Lot")
        people, shifts = self._by_code(payload)
        self.assertEqual(payload["yard"], "Range Lot")
        self.assertEqual(
            [(s["check_in"], s["check_out"]) for s in shifts["KV-RNG-001"]],
            [
                ("2026-09-01T07:12", "2026-09-01T18:42"),
                ("2026-09-02T19:00", "2026-09-03T07:00"),
            ],
        )
        self.assertEqual(shifts["KV-RNG-001"][0]["out_source"], "punch")
        self.assertFalse(shifts["KV-RNG-001"][0]["support"])
        self.assertTrue(people["KV-RNG-001"]["on_roster"])
        self.assertEqual(people["KV-RNG-001"]["first_shift_date"], "2026-09-01")
        # On the roster without a shift, so the caller can count the days.
        self.assertTrue(people["KV-RNG-002"]["on_roster"])
        self.assertNotIn("KV-RNG-002", shifts)
        self.assertTrue(shifts["KV-RNG-003"][0]["support"])
        self.assertFalse(people["KV-RNG-003"]["on_roster"])
        self.assertNotIn("KV-RNG-004", people)

    def test_own_staff_helping_at_another_lot_is_support(self):
        self._shift(self.employee, "2026-09-05 13:00", 5, self.other_yard)
        _people, shifts = self._by_code(self._read(yard="Range Lot"))
        self.assertEqual(shifts["KV-RNG-001"][0]["yard"], "Other Range Lot")
        self.assertTrue(shifts["KV-RNG-001"][0]["support"])

    def test_roaming_department_is_not_support(self):
        self.yard.timesheet_home_and_punch = True
        self._shift(self.employee, "2026-09-05 07:00", 12, self.other_yard)
        _people, shifts = self._by_code(self._read(yard="Range Lot"))
        self.assertFalse(shifts["KV-RNG-001"][0]["support"])

    def test_range_uses_vietnam_days(self):
        self._shift(self.employee, "2026-08-31 23:30", 0.5, self.yard)
        self._shift(self.employee, "2026-09-01 00:10", 6, self.yard)
        self._shift(self.employee, "2026-09-03 23:50", 0.1, self.yard)
        self._shift(self.employee, "2026-09-04 00:00", 6, self.yard)
        _people, shifts = self._by_code(
            self._read(yard="Range Lot", date_from="2026-09-01", date_to="2026-09-03")
        )
        self.assertEqual(
            [s["check_in"] for s in shifts["KV-RNG-001"]],
            ["2026-09-01T00:10", "2026-09-03T23:50"],
        )

    def test_open_manual_and_corrected_check_out(self):
        manual = self._shift(self.employee, "2026-09-01 07:00", None, self.yard)
        manual._close_open_punch(manual.check_in + timedelta(hours=8))
        corrected = self._shift(self.employee, "2026-09-02 07:00", 8, self.yard)
        corrected.sudo()._write({
            "effective_check_out": corrected.check_in + timedelta(hours=12)
        })
        corrected.invalidate_recordset()
        self._shift(self.employee, "2026-09-03 07:00", None, self.yard)
        _people, shifts = self._by_code(self._read(yard="Range Lot"))
        self.assertEqual(
            [(s["check_out"], s["out_source"]) for s in shifts["KV-RNG-001"]],
            [
                ("2026-09-01T15:00", "manual"),
                ("2026-09-02T19:00", "corrected"),
                ("", ""),
            ],
        )

    def test_captain_reads_only_authorized_people(self):
        self._shift(self.visitor, "2026-09-03 13:00", 6, self.yard)
        self._shift(self.visitor, "2026-09-04 07:00", 12, self.other_yard)
        self._shift(self.outsider, "2026-09-04 07:00", 12, self.other_yard)
        with self.assertRaises(BridgeHttpError) as caught:
            self._read(yard="Other Range Lot")
        self.assertEqual(caught.exception.status, 403)
        # A visitor's shifts elsewhere stay hidden, so absence is not claimed.
        people, shifts = self._by_code(self._read(emp_code="KV-RNG-003"))
        self.assertEqual(len(shifts["KV-RNG-003"]), 1)
        self.assertFalse(people["KV-RNG-003"]["on_roster"])
        with self.assertRaises(BridgeHttpError):
            self._read(emp_code="KV-RNG-004")
        people, shifts = self._by_code(
            self._read(self.manager, emp_code="KV-RNG-003")
        )
        self.assertEqual(len(shifts["KV-RNG-003"]), 2)
        self.assertTrue(people["KV-RNG-003"]["on_roster"])

    def test_officer_learns_nothing_about_employees_they_do_not_manage(self):
        self._shift(self.visitor, "2026-09-03 13:00", 6, self.other_yard)
        # With and without hidden shifts the answer is the same.
        for code in ("KV-RNG-003", "KV-RNG-004"):
            people, shifts = self._by_code(self._read(self.officer, emp_code=code))
            self.assertNotIn(code, shifts)
            self.assertFalse(people[code]["on_roster"])
            self.assertEqual(people[code]["first_shift_date"], "")
        self.visitor.attendance_manager_id = self.officer
        people, shifts = self._by_code(self._read(self.officer, emp_code="KV-RNG-003"))
        self.assertEqual(len(shifts["KV-RNG-003"]), 1)
        self.assertTrue(people["KV-RNG-003"]["on_roster"])

    def test_scope_and_range_limits(self):
        # One authorized lot is the default; an officer must name a lot or person.
        self.assertEqual(self._read()["yard"], "Range Lot")
        for user, args in (
            (self.officer, {}),
            (self.captain, {"date_from": "2026-09-02", "date_to": "2026-09-01"}),
            (self.captain, {"date_from": "2026-01-01"}),
            (self.captain, {"date_from": "tháng 9"}),
        ):
            with self.assertRaises(BridgeHttpError) as caught:
                self._read(user, **args)
            self.assertEqual(caught.exception.status, 400)

    def test_query_count_does_not_grow_with_shifts(self):
        def count():
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            self._read(yard="Range Lot")
            return self.env.cr.sql_log_count - before

        self._shift(self.employee, "2026-09-01 07:00", 12, self.yard)
        count()
        single = count()
        for day in range(2, 25):
            self._shift(self.employee, f"2026-09-{day:02d} 07:00", 12, self.yard)
        self.assertLessEqual(count(), single + 3)

    def test_route_needs_a_delegation_token(self):
        self._shift(self.employee, "2026-09-01 07:12", 11.5, self.yard)
        secret = "punch-range-test-secret"
        self.env["ir.config_parameter"].sudo().set_param(ICP_JWT_SECRET, secret)
        url = "/attendance/punch-range?date_from=2026-09-01&date_to=2026-09-30"
        self.assertEqual(self.url_open(url).status_code, 401)

        def part(value):
            raw = json.dumps(value).encode()
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        head = part({"alg": "HS256", "typ": "JWT"}) + "." + part({
            "iss": "platform",
            "sub": "test",
            "aud": "odoo-agent",
            "exp": int(time.time()) + 60,
            "scope": "odoo.chat",
            "odoo_uid": self.captain.id,
        })
        signature = hmac.new(secret.encode(), head.encode(), hashlib.sha256).digest()
        token = f"{head}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"
        self.env.cr.execute("SET LOCAL jit = on")
        response = self.url_open(url, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 200)
        # Compiling a captain's record rules takes longer than odoo-agent waits.
        self.env.cr.execute("SHOW jit")
        self.assertEqual(self.env.cr.fetchone()[0], "off")
        self.assertEqual(response.json()["shifts"][0]["check_in"], "2026-09-01T07:12")
