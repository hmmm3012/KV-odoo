# -*- coding: utf-8 -*-

from datetime import date

from odoo.tests.common import tagged

from .test_lookups import BridgeHttpCase


@tagged("post_install", "-at_install")
class TestHrLists(BridgeHttpCase):
    def _person(self, code, department=None, **vals):
        return self.env["hr.employee"].create({
            "name": f"List Person {code}",
            "emp_code": code,
            "company_id": self.company.id,
            "department_id": (department or self.yard).id,
            **vals,
        })

    def _codes(self, rows):
        return [row["emp_code"] for row in rows]

    # -- birthdays ------------------------------------------------------
    def test_birthdays_by_month(self):
        self._person("L1", birthday=date(1990, 3, 20))
        self._person("L2", birthday=date(1985, 3, 5))
        self._person("L3", birthday=date(1985, 4, 5))
        self._person("L4", birthday=date(1985, 3, 6)).action_archive()
        self._person("L5", self.other_yard, birthday=date(1985, 3, 7))
        data = self._get(self.hr_only, "/employees/birthdays", month="3")
        self.assertEqual(self._codes(data["birthdays"]), ["L2", "L1"])
        self.assertEqual(data["birthdays"][0], {
            "name": "List Person L2",
            "emp_code": "L2",
            "department": self.yard.name,
            "birthday": "1985-03-05",
        })
        self.assertEqual((data["total"], data["truncated"], data["next_offset"]), (2, False, None))
        self.assertEqual(data["without_birthday"], 1)
        data = self._get(self.hr_only, "/employees/birthdays", month="3", include_former="1")
        self.assertEqual(
            [(row["emp_code"], row["status"]) for row in data["birthdays"]],
            [("L2", "working"), ("L4", "left"), ("L1", "working")],
        )

    def test_birthdays_by_range(self):
        self._person("L1", birthday=date(1990, 1, 3))
        self._person("L2", birthday=date(1985, 12, 30))
        self._person("L3", birthday=date(1985, 1, 20))
        self._person("L4", birthday=date(1992, 2, 29))
        get = lambda start, end: self._codes(self._get(
            self.hr_only, "/employees/birthdays", date_from=start, date_to=end
        )["birthdays"])
        self.assertEqual(get("2026-12-28", "2027-01-05"), ["L2", "L1"])
        self.assertEqual(get("2027-02-28", "2027-02-28"), ["L4"])
        self.assertEqual(get("2028-02-28", "2028-02-28"), [])
        self.assertEqual(get("2028-02-29", "2028-02-29"), ["L4"])

    def test_list_is_cut_and_continued(self):
        for index in range(5):
            self._person(f"L{index}", birthday=date(1990, 3, index + 1))
        first = self._get(self.hr_only, "/employees/birthdays", month="3", limit="3")
        self.assertEqual((first["total"], first["truncated"], first["next_offset"]), (5, True, 3))
        rest = self._get(self.hr_only, "/employees/birthdays", month="3", limit="3", offset="3")
        self.assertEqual((rest["truncated"], rest["next_offset"]), (False, None))
        self.assertEqual(
            self._codes(first["birthdays"] + rest["birthdays"]), ["L0", "L1", "L2", "L3", "L4"]
        )

    def test_bad_input(self):
        for query in (
            {}, {"month": "13"}, {"month": "2026-03"}, {"date_from": "2026-01-01"},
            {"date_from": "2026-01-02", "date_to": "2026-01-01"},
            {"date_from": "2026-01-01", "date_to": "2027-06-01"},
            {"month": "3", "date_from": "2026-01-01", "date_to": "2026-01-02"},
            {"month": "3", "limit": "0"},
        ):
            self._get(self.hr_only, "/employees/birthdays", status=400, **query)
        for query in ({}, {"date": "2026-01-01", "date_to": "2026-01-02"}):
            self._get(self.contract_manager, "/contracts/ending", status=400, **query)

    # -- contracts ------------------------------------------------------
    def _contract(self, employee, start, end=False):
        return self.env["hr.version"].create({
            "employee_id": employee.id,
            "date_version": start,
            "contract_date_start": start,
            "contract_date_end": end,
        })

    def test_contracts_ending(self):
        ends = date(2027, 1, 31)
        single = self._person("L1")
        self._contract(single, date(2026, 2, 1), ends)
        renewed = self._person("L2")
        self._contract(renewed, date(2026, 2, 1), ends)
        self._contract(renewed, date(2027, 2, 1), date(2028, 1, 31))
        self._contract(self._person("L3"), date(2026, 3, 1))
        gone = self._person("L4")
        self._contract(gone, date(2026, 2, 1), ends)
        gone.action_archive()
        self._contract(self._person("L5", self.other_yard), date(2026, 2, 1), ends)
        early = self._person("L6")
        self._contract(early, date(2026, 2, 1), date(2027, 1, 5))

        data = self._get(self.contract_manager, "/contracts/ending", date="2027-01-31")
        self.assertEqual(data["contracts"], [{
            "name": "List Person L1",
            "emp_code": "L1",
            "department": self.yard.name,
            "contract_end": "2027-01-31",
        }])
        self.assertEqual(data["without_end_date"], 1)
        self.assertEqual(data["without_contract"], 1)  # the employee of the base case
        query = {"date_from": "2027-01-01", "date_to": "2027-01-31"}
        data = self._get(self.contract_manager, "/contracts/ending", **query)
        self.assertEqual(self._codes(data["contracts"]), ["L6", "L1"])
        data = self._get(
            self.contract_manager, "/contracts/ending", include_former="1",
            yard=self.yard.name, **query,
        )
        self.assertEqual(
            [(row["emp_code"], row["status"]) for row in data["contracts"]],
            [("L6", "working"), ("L1", "working"), ("L4", "left")],
        )

    # -- yard filter ----------------------------------------------------
    def test_yard_filter_for_an_ordinary_hr_user(self):
        self._person("L1", birthday=date(1990, 3, 20))
        self._person("L2", self.other_yard, birthday=date(1990, 3, 21))
        office = self.env["hr.department"].create(
            {"name": "List Office", "company_id": self.company.id}
        )
        self._person("L3", office, birthday=date(1990, 3, 22))
        everywhere = self._user("hr_all", "hr.group_hr_user", self.env["hr.department"])
        self.assertFalse(everywhere.has_group("hr_attendance.group_hr_attendance_officer"))
        for unit, code in ((self.yard, "L1"), (self.other_yard, "L2"), (office, "L3")):
            data = self._get(everywhere, "/employees/birthdays", month="3", yard=unit.name)
            self.assertEqual(self._codes(data["birthdays"]), [code])
        data = self._get(self.hr_only, "/employees/birthdays", month="3", yard=self.yard.name)
        self.assertEqual(self._codes(data["birthdays"]), ["L1"])
        refused = self._get(
            self.hr_only, "/employees/birthdays", status=403, month="3", yard=self.other_yard.name
        )
        self.assertEqual(refused["error"], "forbidden")
        self._get(
            self.captain, "/employees/birthdays", status=403, month="3", yard=self.yard.name
        )
        # Attendance routes keep their own right.
        self._get(self.hr_only, "/attendance/units", status=403)

    # -- rights ---------------------------------------------------------
    def test_only_hr_reads_the_lists(self):
        for user in (self.captain, self._user("plain", "base.group_user", self.yard)):
            refused = self._get(user, "/employees/birthdays", status=403, month="3")
            self.assertEqual(refused["error"], "hr_only")
            self.assertIn("nhân sự", refused["message"])
        # Odoo hides contract dates from an HR user without the contract right.
        for user in (self.captain, self.hr_only, self.officer):
            refused = self._get(user, "/contracts/ending", status=403, date="2027-01-31")
            self.assertEqual(refused["error"], "hr_only")
