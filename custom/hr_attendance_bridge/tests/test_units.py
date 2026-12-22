# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError


@tagged("post_install", "-at_install")
class TestAttendanceBridgeUnits(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("vi_VN")
        cls.main = cls.env["res.company"].create({"name": "Công ty Sao Mai"})
        cls.twin = cls.env["res.company"].create({"name": "Công ty Bình Minh"})
        cls.lot = cls._unit("QTT", cls.main, "Bãi xe Quảng Trường Tím")
        cls.empty_twin = cls._unit("qtt", cls.twin, "QTT")
        cls.big_lot = cls._unit("AEONXY", cls.main, "AEON Xuân Yên")
        cls.hr = cls._unit("Phòng HCNS", cls.main, "Văn phòng Số Một")
        cls.hr.with_context(lang="vi_VN").name = "Phòng Nhân sự"
        cls.training = cls._unit("Phòng Nghiệp vụ & Đào tạo", cls.main)
        cls.training_twin = cls._unit("Phòng Nghiệp vụ & Đào tạo", cls.twin)
        cls.field_team = cls._unit("Nghiệp vụ bãi xe", cls.main)
        cls.accounts = cls._unit("Phòng Kế toán", cls.main)
        cls.accounts_twin = cls._unit("Phòng Kế toán", cls.twin)
        cls.accounts.attendance_location_id = cls.hr.attendance_location_id
        cls.worker = cls._employee("Test Một", "TST-U-001", cls.lot)
        cls.hr_worker = cls._employee("Test Hai", "TST-U-002", cls.hr)
        cls.accounts_worker = cls._employee("Test Ba", "TST-U-003", cls.accounts)
        cls.twin_worker = cls._employee("Test Bốn", "TST-U-004", cls.accounts_twin)
        cls.trainer = cls._employee("Test Năm", "TST-U-005", cls.training)
        cls.shift = cls._open(cls.worker, cls.lot)
        cls._open(cls.hr_worker, cls.hr)
        cls._open(cls.accounts_worker, cls.accounts)
        cls._open(cls.twin_worker, cls.accounts_twin)
        cls._open(cls.trainer, cls.training)
        companies = [(6, 0, (cls.main | cls.twin).ids)]
        cls.officer = new_test_user(
            cls.env,
            login="unit_officer",
            groups="hr.group_hr_user,hr_attendance.group_hr_attendance_manager",
            company_id=cls.main.id,
            company_ids=companies,
        )
        cls.limited_officer = new_test_user(
            cls.env,
            login="unit_limited_officer",
            groups="hr_attendance.group_hr_attendance_officer",
            company_id=cls.main.id,
            company_ids=companies,
        )
        cls.limited_officer.hr_authorized_department_ids = cls.big_lot
        cls.captain = new_test_user(
            cls.env,
            login="unit_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
            company_id=cls.main.id,
            company_ids=[(6, 0, cls.main.ids)],
        )
        cls.captain.hr_authorized_department_ids = cls.lot

    @classmethod
    def _unit(cls, name, company, workplace=None):
        values = {"name": name, "company_id": company.id}
        if workplace:
            values["attendance_location_id"] = cls.env["hr.attendance.location"].create({
                "name": workplace,
                "latitude": 10.8,
                "longitude": 106.6,
                "allowed_radius_meters": 250,
                "max_gps_accuracy_meters": 80,
                "company_id": company.id,
            }).id
        return cls.env["hr.department"].create(values)

    @classmethod
    def _employee(cls, name, code, department):
        return cls.env["hr.employee"].create({
            "name": name,
            "emp_code": code,
            "company_id": department.company_id.id,
            "department_id": department.id,
        })

    @classmethod
    def _open(cls, employee, department):
        return cls.env["hr.attendance"].create({
            "employee_id": employee.id,
            "check_in": fields.Datetime.now() - timedelta(minutes=5),
            "in_department_id": department.id,
            "in_location_id": department.attendance_location_id.id,
        })

    def _bridge(self, user=None):
        return self.env["hr.attendance.bridge"].with_user(user or self.officer)

    def _find(self, text, user=None, employee=None):
        bridge = self._bridge(user)
        return bridge._department(bridge.env, text, employee)

    def _fails(self, text, user=None):
        with self.assertRaises(BridgeHttpError) as caught:
            self._find(text, user)
        return caught.exception

    def _queue(self, yard, user=None):
        day = self._bridge()._attendance_local_day(self.shift)
        return self._bridge(user).lookup_yard_queue(
            {"yard": yard, "date": fields.Date.to_string(day), "filter": "all"}
        )

    def test_unused_twin_does_not_hide_the_real_lot(self):
        for text in ("QTT", "qtt", "bãi QTT", "Bãi xe qtt"):
            self.assertEqual(self._find(text), self.lot, text)
        payload = self._queue("QTT")
        self.assertEqual([row["emp_code"] for row in payload["shifts"]], ["TST-U-001"])
        self.assertEqual(payload["unit"]["label"], "QTT (Công ty Sao Mai)")
        self.assertEqual(
            payload["unit"]["skipped_without_shifts"], ["qtt (Công ty Bình Minh)"]
        )

    def test_workplace_names_and_abbreviations(self):
        for text in (
            "Quảng Trường Tím", "quang truong tim", "quảng trường", "qttim",
        ):
            self.assertEqual(self._find(text), self.lot, text)
        for text in ("AEON Xuân Yên", "aeon xuan yen", "axy", "aeon xy", "Xuân Yên"):
            self.assertEqual(self._find(text), self.big_lot, text)

    def test_department_names(self):
        for text in (
            "Phòng HCNS", "phcns", "HCNS", "Phòng nhân sự", "nhan su", "phòng hành chính nhân sự",
        ):
            self.assertEqual(self._find(text), self.hr, text)
        for text in (
            "Phòng nghiệp vụ", "phong nghiep vu", "Phòng Nghiệp vụ và Đào tạo",
            "Phòng Nghiệp vụ & Đào tạo", "phòng đào tạo", "Phòng nghiệp vụ Sao Mai",
            "Phòng Nghiệp vụ & Đào tạo (Công ty Sao Mai)",
        ):
            self.assertEqual(self._find(text), self.training, text)
        self.assertEqual(
            self._find("Phòng Nghiệp vụ & Đào tạo (Công ty Bình Minh)"), self.training_twin
        )

    def test_several_used_units_are_offered_not_picked(self):
        error = self._fails("phòng kế toán")
        self.assertEqual((error.status, error.code), (400, "unit_ambiguous"))
        self.assertEqual(
            sorted(error.extra["options"]),
            ["Phòng Kế toán (Công ty Bình Minh)", "Phòng Kế toán (Công ty Sao Mai)"],
        )
        for option in error.extra["options"]:
            self.assertIn(option, error.message)
            self.assertTrue(self._find(option))
        self.assertEqual(
            self._find("phòng kế toán", employee=self.twin_worker), self.accounts_twin
        )

    def test_bare_name_keeps_both_spellings(self):
        plain = self._unit("Kinh doanh", self.twin)
        office = self._unit("Phòng Kinh Doanh", self.main)
        for index, unit in enumerate((plain, office)):
            self._open(self._employee("Test Bán", f"TST-U-1{index}", unit), unit)
        error = self._fails("kinh doanh")
        self.assertEqual(error.code, "unit_ambiguous")
        self.assertEqual(
            {self._find(option) for option in error.extra["options"]}, {plain, office}
        )
        self.assertEqual(self._find("phòng kinh doanh"), office)

    def test_write_asks_instead_of_using_the_shift_shortcut(self):
        bridge = self._bridge()
        with self.assertRaises(BridgeHttpError) as caught:
            bridge._department(bridge.env, "QTT", self.trainer, for_write=True)
        self.assertEqual(caught.exception.code, "unit_ambiguous")
        self.assertEqual(
            bridge._department(bridge.env, "QTT", self.worker, for_write=True), self.lot
        )

    def test_same_name_in_one_company_gets_distinct_labels(self):
        second = self._unit("AEONXY", self.main)
        self._open(self._employee("Test Sáu", "TST-U-006", second), second)
        self._open(self._employee("Test Bảy", "TST-U-007", self.big_lot), self.big_lot)
        options = self._fails("AEONXY").extra["options"]
        self.assertEqual(len(set(options)), 2)
        self.assertEqual({self._find(option) for option in options}, {second, self.big_lot})

    def test_unknown_name(self):
        error = self._fails("Khu Không Có")
        self.assertEqual((error.status, error.code), (400, "unit_not_found"))

    def test_captain_sees_only_own_units(self):
        payload = self._bridge(self.captain).lookup_units({})
        self.assertEqual([row["label"] for row in payload["units"]], ["QTT"])
        self.assertEqual(self._find("quang truong tim", self.captain), self.lot)
        self.assertEqual(self._fails("AEONXY", self.captain).status, 403)
        error = self._fails("aeon xy", self.captain)
        self.assertNotIn("AEONXY", f"{error.message}{error.extra}")

    def test_limited_officer_follows_department_rule(self):
        payload = self._bridge(self.limited_officer).lookup_units({})
        self.assertEqual([row["label"] for row in payload["units"]], ["AEONXY"])
        self.assertEqual(self._fails("QTT", self.limited_officer).status, 403)

    def test_user_without_attendance_role_is_refused(self):
        user = new_test_user(self.env, login="unit_nobody", groups="base.group_user")
        with self.assertRaises(BridgeHttpError) as caught:
            self._bridge(user).lookup_units({})
        self.assertEqual(caught.exception.status, 403)

    def test_units_list_has_no_ids_and_resolves_q(self):
        payload = self._bridge().lookup_units({"q": "nhân sự"})
        self.assertEqual(payload["match"]["label"], "Phòng HCNS")
        row = next(row for row in payload["units"] if row["label"] == "Phòng HCNS")
        self.assertEqual(set(row), {"label", "company", "other_names"})
        self.assertIn("Phòng Nhân sự", row["other_names"])

    def test_shared_office_does_not_mix_departments(self):
        codes = [row["emp_code"] for row in self._queue("Phòng HCNS")["shifts"]]
        self.assertEqual(codes, ["TST-U-002"])

    def test_timesheet_by_department(self):
        day = fields.Date.to_string(self._bridge()._attendance_local_day(self.shift))
        payload = self._bridge().lookup_timesheet(
            {"yard": "phòng nghiệp vụ", "date_from": day, "date_to": day}
        )
        self.assertEqual(payload["timesheet"]["yard"], "Phòng Nghiệp vụ & Đào tạo")
        codes = [
            row["emp_code"]
            for block in payload["timesheet"]["blocks"]
            for row in block["rows"]
        ]
        self.assertEqual(codes, ["TST-U-005"])

    def _range(self, user=None, **args):
        day = fields.Date.to_string(self._bridge()._attendance_local_day(self.shift))
        return self._bridge(user).lookup_punch_range(
            {"date_from": day, "date_to": day, **args}
        )

    def _range_codes(self, payload):
        codes = {row["employee_id"]: row["emp_code"] for row in payload["people"]}
        return sorted(codes[row["employee_id"]] for row in payload["shifts"])

    def test_punch_range_reads_lots_and_departments_by_any_name(self):
        for text, label, codes in (
            ("bãi qtt", "QTT (Công ty Sao Mai)", ["TST-U-001"]),
            ("quang truong tim", "QTT (Công ty Sao Mai)", ["TST-U-001"]),
            ("phòng nhân sự", "Phòng HCNS", ["TST-U-002"]),
            ("phcns", "Phòng HCNS", ["TST-U-002"]),
        ):
            payload = self._range(yard=text)
            self.assertEqual(payload["unit"]["label"], label, text)
            self.assertEqual(self._range_codes(payload), codes, text)
        self.assertEqual(
            self._range(yard="QTT")["unit"]["skipped_without_shifts"],
            ["qtt (Công ty Bình Minh)"],
        )

    def test_punch_range_offers_units_with_one_name(self):
        with self.assertRaises(BridgeHttpError) as caught:
            self._range(yard="phòng kế toán")
        self.assertEqual(caught.exception.code, "unit_ambiguous")
        codes = [
            self._range_codes(self._range(yard=option))
            for option in caught.exception.extra["options"]
        ]
        self.assertEqual(sorted(codes), [["TST-U-003"], ["TST-U-004"]])
        # A person's own department settles it.
        payload = self._range(yard="phòng kế toán", emp_code="TST-U-004")
        self.assertEqual(payload["unit"]["label"], "Phòng Kế toán (Công ty Bình Minh)")
        self.assertEqual(self._range_codes(payload), ["TST-U-004"])

    def test_punch_range_follows_department_rules(self):
        self.assertEqual(self._range(self.captain)["unit"]["label"], "QTT")
        for user, yard in (
            (self.captain, "AEONXY"),
            (self.captain, "Phòng HCNS"),
            (self.limited_officer, "QTT"),
        ):
            with self.assertRaises(BridgeHttpError) as caught:
                self._range(user, yard=yard)
            self.assertEqual(caught.exception.status, 403)
        payload = self._range(self.limited_officer, yard="AEONXY")
        self.assertEqual(payload["unit"]["label"], "AEONXY")
        self.assertEqual(payload["shifts"], [])
        with self.assertRaises(BridgeHttpError) as caught:
            self._range(yard="Khu Không Có")
        self.assertEqual(caught.exception.code, "unit_not_found")
