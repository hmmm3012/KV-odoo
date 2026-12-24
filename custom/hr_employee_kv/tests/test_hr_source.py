# -*- coding: utf-8 -*-
"""Nguồn nhân sự: referral names stay on the employee and on the form."""
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHrSourceReferral(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not about attendance: with the portal installed, a new employee would need a
        # code for an attendance PIN.
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_attendance=True))

    def test_source_selection_is_the_existing_field(self):
        selection = dict(self.env["hr.employee"]._fields["emp_hr_source"].selection)
        self.assertEqual(
            selection,
            {
                "internal_referral": "Nội bộ giới thiệu",
                "hr_recruitment": "Phòng nhân sự tuyển dụng",
                "other_parking_referral": "Bãi xe khác giới thiệu",
            },
        )
        self.assertEqual(
            self.env["hr.employee"]._fields["emp_internal_referrer"].string,
            "Tên nhân viên giới thiệu",
        )
        self.assertEqual(
            self.env["hr.employee"]._fields["emp_other_parking_referrer"].string,
            "Tên người hoặc bãi xe giới thiệu",
        )

    def test_referral_names_are_stored_on_the_employee(self):
        employee = self.env["hr.employee"].create({
            "name": "KV TEST NGUON",
            "emp_hr_source": "internal_referral",
            "emp_internal_referrer": "Nguyễn Văn An",
        })
        self.assertEqual(employee.emp_internal_referrer, "Nguyễn Văn An")
        self.assertFalse(employee.emp_other_parking_referrer)

        employee.write({
            "emp_hr_source": "other_parking_referral",
            "emp_other_parking_referrer": "Bãi xe Hòa Bình / Trần Thị B",
        })
        self.assertEqual(employee.emp_hr_source, "other_parking_referral")
        self.assertEqual(employee.emp_other_parking_referrer, "Bãi xe Hòa Bình / Trần Thị B")
        # Switching source keeps the text; the form hides the field that does not match.
        self.assertEqual(employee.emp_internal_referrer, "Nguyễn Văn An")

        employee.write({"emp_hr_source": "hr_recruitment"})
        self.assertEqual(employee.emp_internal_referrer, "Nguyễn Văn An")
        self.assertEqual(employee.emp_other_parking_referrer, "Bãi xe Hòa Bình / Trần Thị B")

    def test_employee_form_shows_referral_fields_only_for_matching_source(self):
        view = self.env.ref("hr_employee_kv.view_employee_form_inherit_addresses")
        arch = view.arch
        self.assertIn('name="emp_hr_source"', arch)
        self.assertIn(
            'name="emp_internal_referrer" invisible="emp_hr_source != \'internal_referral\'"',
            arch,
        )
        self.assertIn(
            'name="emp_other_parking_referrer" invisible="emp_hr_source != \'other_parking_referral\'"',
            arch,
        )

        combined = self.env["hr.employee"].get_view(view_type="form")["arch"]
        self.assertIn("emp_internal_referrer", combined)
        self.assertIn("emp_other_parking_referrer", combined)
        self.assertIn("internal_referral", combined)
        self.assertIn("other_parking_referral", combined)
