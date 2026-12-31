# -*- coding: utf-8 -*-

import time
from unittest.mock import patch
from urllib.parse import urlencode

from odoo import fields
from odoo.tests.common import HttpCase, tagged

from .test_platform_user_lookup import SECRET, sign
from .test_proposal_writes import ProposalCase


class BridgeHttpCase(ProposalCase, HttpCase):
    """The read routes over HTTP, with a real token for each user."""

    def setUp(self):
        super().setUp()
        env_patch = patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": SECRET})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def _get(self, user, route, status=200, **query):
        token = sign({
            "sub": f"test-{user.id}",
            "aud": "odoo-agent",
            "odoo_uid": user.id,
            "exp": int(time.time()) + 60,
        })
        response = self.url_open(
            f"{route}?{urlencode(query)}", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()


@tagged("post_install", "-at_install")
class TestBridgeLookups(BridgeHttpCase):
    def test_token_is_required(self):
        for route in ("/attendance/shifts", "/employees", "/kpi/sheet", "/attendance/allowances",
                      "/employees/birthdays", "/contracts/ending"):
            self.assertEqual(self.url_open(route).status_code, 401, route)

    def test_shifts(self):
        shift = self._shift(hours=10)
        day = fields.Date.to_string(self.env["hr.attendance"]._local_day(shift.check_in))
        query = {"emp_code": self.employee.emp_code, "date": day}
        [row] = self._get(self.captain, "/attendance/shifts", **query)["shifts"]
        self.assertEqual(row["attendance_id"], shift.id)
        self.assertEqual(row["emp_code"], self.employee.emp_code)
        self.assertEqual((row["date"], row["yard"]), (day, self.yard.name))
        self.assertAlmostEqual(row["wage_hours"], 8.0, places=2)
        self.assertAlmostEqual(row["overtime_candidate_hours"], 2.0, places=2)
        self.assertTrue(row["can_decide_session"])
        self.assertEqual(
            len(self._get(self.officer, "/attendance/shifts", yard=self.yard.name, **query)["shifts"]), 1
        )
        self.assertEqual(self._get(self.other_captain, "/attendance/shifts", **query)["shifts"], [])
        self._get(self.captain, "/attendance/shifts", status=400, date=day)

    def test_employees(self):
        expected = {
            "name": self.employee.name,
            "emp_code": self.employee.emp_code,
            "department": self.yard.name,
            "job": "",
        }
        for query in ({"emp_code": "KV-PROP-001"}, {"name": "proposal employee"}):
            self.assertEqual(
                self._get(self.captain, "/employees", **query)["employees"], [expected]
            )
            self.assertEqual(self._get(self.other_captain, "/employees", **query)["employees"], [])
        self._get(self.captain, "/employees", status=400)

    def test_former_employees_are_for_hr_only(self):
        former = self.env["hr.employee"].create({
            "name": "Proposal Employee Former",
            "emp_code": "KV-PROP-900",
            "company_id": self.company.id,
            "department_id": self.yard.id,
        })
        outside = self.env["hr.employee"].create({
            "name": "Proposal Employee Outside",
            "emp_code": "KV-PROP-901",
            "company_id": self.company.id,
            "department_id": self.other_yard.id,
        })
        (former | outside).action_archive()
        query = {"name": "proposal employee"}
        for user in (self.captain, self.officer, self.hr_only):
            [row] = self._get(user, "/employees", **query)["employees"]
            self.assertEqual(set(row), {"name", "emp_code", "department", "job"})

        # The HR account is limited to its yard, so the other yard stays hidden.
        found = self._get(self.hr_only, "/employees", include_former="1", **query)
        self.assertTrue(found["former_included"])
        self.assertFalse(found["truncated"])
        self.assertEqual(
            found["employees"],
            [
                {"name": self.employee.name, "emp_code": "KV-PROP-001",
                 "department": self.yard.name, "job": "", "status": "working"},
                {"name": former.name, "emp_code": "KV-PROP-900",
                 "department": self.yard.name, "job": "", "status": "left"},
            ],
        )
        [row] = self._get(
            self.hr_only, "/employees", include_former="1", emp_code="KV-PROP-900"
        )["employees"]
        self.assertEqual(row["status"], "left")

        for user in (self.captain, self.hr_only):
            self.assertEqual(
                self._get(user, "/employees", include_former="0", **query),
                self._get(user, "/employees", **query),
            )
        refused = self._get(self.captain, "/employees", include_former="1", **query)
        self.assertFalse(refused["former_included"])
        self.assertEqual([row["emp_code"] for row in refused["employees"]], ["KV-PROP-001"])
        self._get(self.hr_only, "/employees", status=400, include_former="maybe", **query)

    def test_kpi_sheet(self):
        month = self.today.replace(day=1)
        query = {"yard": self.yard.name, "month": month.strftime("%Y-%m")}
        self._get(self.captain, "/kpi/sheet", status=404, **query)
        sheet = self.env["hr.kpi.monthly.sheet"].create(
            {"department_id": self.yard.id, "month_date": month}
        )
        self._write(self.captain, "kpi.score_set", {
            "emp_code": self.employee.emp_code,
            "date": fields.Date.to_string(self.today),
            "criterion": "A_SAFETY",
            "deduction_percent": 20,
        })
        data = self._get(self.captain, "/kpi/sheet", **query)
        self.assertEqual(
            {key: data["sheet"][key] for key in ("id", "state", "month", "department")},
            {
                "id": str(sheet.id),
                "state": "draft",
                "month": fields.Date.to_string(month),
                "department": self.yard.name,
            },
        )
        [person] = data["employees"]
        self.assertEqual(person["emp_code"], self.employee.emp_code)
        self.assertAlmostEqual(person["total_deduction_percent"], 20.0, places=2)
        [line] = [line for line in data["daily_lines"] if line["is_fail"]]
        self.assertEqual(line["criterion_code"], "A_SAFETY")
        self.assertEqual(line["date"], fields.Date.to_string(self.today))
        refused = self._get(self.hr_only, "/kpi/sheet", status=403, **query)
        self.assertIn("quyền xem KPI", refused["message"])
        self._get(self.other_captain, "/kpi/sheet", status=403, **query)

    def test_allowances(self):
        allowance = self.env["hr.attendance.daily.allowance"].create({
            "employee_id": self.employee.id,
            "department_id": self.yard.id,
            "date": self.today,
            "allowance_type": "gate_in",
        })
        day = fields.Date.to_string(self.today)
        for query in (
            {},
            {"yard": self.yard.name},
            {"emp_code": self.employee.emp_code},
        ):
            [row] = self._get(self.captain, "/attendance/allowances", date=day, **query)["allowances"]
            self.assertEqual(row["id"], str(allowance.id))
            self.assertEqual(
                (row["emp_code"], row["yard"], row["date"], row["allowance_type"], row["label"]),
                (self.employee.emp_code, self.yard.name, day, "gate_in", "PC ngồi cổng vào"),
            )
        self.assertEqual(
            self._get(self.other_captain, "/attendance/allowances", date=day)["allowances"], []
        )
        self._get(
            self.other_captain, "/attendance/allowances", status=403, date=day, yard=self.yard.name
        )
        self._get(self.captain, "/attendance/allowances", status=400, date="24/12/2026")
