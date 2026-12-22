# -*- coding: utf-8 -*-

from odoo.tests.common import TransactionCase, new_test_user, tagged

PROFILE_KEYS = {
    "odoo_uid",
    "name",
    "emp_code",
    "job",
    "login",
    "email",
    "roles",
    "yards",
    "yards_unrestricted",
    "can_read_contracts",
    "can_read_kpi",
}


@tagged("post_install", "-at_install")
class TestAttendanceBridgeWhoami(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.yard = cls.env["hr.department"].create({"name": "AEONBT"})
        cls.other_yard = cls.env["hr.department"].create({"name": "OTHERYARD"})
        cls.job = cls.env["hr.job"].create({"name": "Đội trưởng"})
        cls.captain = new_test_user(
            cls.env,
            login="whoami_bridge_captain",
            name="Captain Login",
            email="captain@example.com",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.yard.id])],
        })
        cls.env["hr.employee"].create({
            "name": "Nguyen Van A",
            "emp_code": "NV001",
            "job_id": cls.job.id,
            "department_id": cls.yard.id,
            "user_id": cls.captain.id,
        })
        cls.officer = new_test_user(
            cls.env,
            login="whoami_bridge_officer",
            name="Officer Login",
            email="officer@example.com",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.officer.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.yard.id, cls.other_yard.id])],
        })
        cls.plain = new_test_user(
            cls.env,
            login="whoami_bridge_plain",
            name="Tran Thi B",
            email="plain@example.com",
            groups="base.group_user",
        )
        cls.admin_user = new_test_user(
            cls.env,
            login="whoami_bridge_admin",
            name="Settings User",
            email="admin@example.com",
            groups="base.group_system",
        )

    def setUp(self):
        super().setUp()
        self.addCleanup(self.env.registry.clear_cache)

    def _profile(self, user):
        return self.env["hr.attendance.bridge"].with_user(user).whoami_profile()

    def test_site_captain_one_yard(self):
        profile = self._profile(self.captain)
        self.assertEqual(set(profile), PROFILE_KEYS)
        self.assertEqual(profile, {
            "odoo_uid": self.captain.id,
            "name": "Nguyen Van A",
            "emp_code": "NV001",
            "job": "Đội trưởng",
            "login": "whoami_bridge_captain",
            "email": "captain@example.com",
            "roles": ["site_captain"],
            "yards": ["AEONBT"],
            "yards_unrestricted": False,
            "can_read_contracts": False,
            "can_read_kpi": True,
        })
        self.assertNotIn("OTHERYARD", profile["yards"])

    def test_officer_yards_are_not_listed(self):
        profile = self._profile(self.officer)
        self.assertEqual(set(profile), PROFILE_KEYS)
        self.assertEqual(profile["odoo_uid"], self.officer.id)
        self.assertEqual(profile["name"], "Officer Login")
        self.assertEqual(profile["login"], "whoami_bridge_officer")
        self.assertEqual(profile["email"], "officer@example.com")
        self.assertEqual(profile["roles"], ["hr_officer"])
        self.assertEqual(profile["yards"], [])
        self.assertTrue(profile["yards_unrestricted"])
        self.assertFalse(profile["can_read_contracts"])
        self.assertTrue(profile["can_read_kpi"])
        self.assertNotIn(self.yard.name, profile["yards"])
        self.assertNotIn(self.other_yard.name, profile["yards"])

    def test_user_without_employee_keeps_uid_and_name(self):
        profile = self._profile(self.plain)
        self.assertEqual(set(profile), PROFILE_KEYS)
        self.assertEqual(profile["odoo_uid"], self.plain.id)
        self.assertEqual(profile["name"], "Tran Thi B")
        self.assertEqual(profile["login"], "whoami_bridge_plain")
        self.assertEqual(profile["email"], "plain@example.com")
        self.assertEqual(profile["emp_code"], "")
        self.assertEqual(profile["job"], "")
        self.assertEqual(profile["roles"], [])
        self.assertEqual(profile["yards"], [])
        self.assertFalse(profile["yards_unrestricted"])
        self.assertFalse(profile["can_read_contracts"])
        self.assertFalse(profile["can_read_kpi"])

    def test_system_group_is_hr_officer_without_a_yard_list(self):
        profile = self._profile(self.admin_user)
        self.assertIn("hr_officer", profile["roles"])
        self.assertNotIn("site_captain", profile["roles"])
        self.assertEqual(profile["yards"], [])
        self.assertTrue(profile["yards_unrestricted"])
        self.assertTrue(profile["can_read_kpi"])
        self.assertEqual(profile["odoo_uid"], self.admin_user.id)
        self.assertEqual(profile["name"], "Settings User")
        self.assertEqual(profile["login"], "whoami_bridge_admin")
        self.assertEqual(profile["email"], "admin@example.com")
