# -*- coding: utf-8 -*-

from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_portal.models.face_pipeline import packing_embedding

from .common import TINY_JPEG_B64, AttendancePortalMixin


def _face_result(vector):
    return {
        "unavailable": False,
        "face_count": 1,
        "quality_reason": False,
        "embedding": vector,
    }


@tagged("post_install", "-at_install")
class TestFaceEnrollmentHistory(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = new_test_user(
            cls.env,
            login="face_hist_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        # Officer record rules cover events of employees they manage.
        cls.employee.attendance_manager_id = cls.officer

    def _patch_face(self, vector):
        return patch(
            "odoo.addons.hr_attendance_portal.models.face_pipeline.process_face",
            return_value=_face_result(vector),
        )

    def test_second_enrollment_keeps_the_first_vector(self):
        employee = self.employee
        with self._patch_face([0.1] * 128):
            employee.write({"attendance_face_image": TINY_JPEG_B64})
        first = employee.attendance_face_enrollment_id
        self.assertEqual(first.source, "face_image")
        self.assertEqual(first.user_id, self.env.user)
        self.assertTrue(first.image)
        first_embedding = first.sudo().embedding
        self.assertTrue(first_embedding)

        with self._patch_face([0.9] * 128):
            employee.write({"attendance_face_image": TINY_JPEG_B64})
        second = employee.attendance_face_enrollment_id
        self.assertEqual(second.previous_enrollment_id, first)
        self.assertEqual(first.sudo().embedding, first_embedding)
        self.assertNotEqual(second.sudo().embedding, first_embedding)
        self.assertEqual(employee.sudo().attendance_face_embedding, second.sudo().embedding)

        _, token = self._issue_token()
        result = self._register(token, "check_in", request_id="face-hist-in")
        self.assertTrue(result["ok"])
        event = self.env["hr.attendance.event"].search([("request_id", "=", "face-hist-in")])
        self.assertEqual(event.face_enrollment_id, second)
        self.assertFalse(event.face_check_skipped)

        with self._patch_face([0.1] * 128):
            employee.write({"attendance_face_image": TINY_JPEG_B64})
        self.assertEqual(event.face_enrollment_id, second)
        self.assertEqual(second.sudo().embedding, employee.attendance_face_enrollment_ids.filtered(
            lambda row: row == second
        ).sudo().embedding)
        self.assertNotEqual(
            employee.sudo().attendance_face_embedding,
            second.sudo().embedding,
        )

    def test_history_cannot_be_rewritten_or_deleted(self):
        with self._patch_face([0.2] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        row = self.employee.attendance_face_enrollment_id
        embedding = row.sudo().embedding
        with self.assertRaises(UserError):
            row.sudo().write({"note": "changed"})
        with self.assertRaises(UserError):
            row.with_user(self.officer).sudo().unlink()
        self.assertEqual(row.sudo().embedding, embedding)
        row.with_context(attendance_face_history_maintenance=True).write({"note": "repair"})
        self.assertEqual(row.note, "repair")

    def test_clear_keeps_the_removed_enrollment(self):
        with self._patch_face([0.3] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        enrolled = self.employee.attendance_face_enrollment_id
        embedding = enrolled.sudo().embedding
        self.employee.write({"attendance_face_image": False})
        cleared = self.employee.attendance_face_enrollment_id
        self.assertEqual(cleared.source, "clear")
        self.assertEqual(cleared.previous_enrollment_id, enrolled)
        self.assertFalse(self.employee.sudo().attendance_face_embedding)
        self.assertEqual(enrolled.sudo().embedding, embedding)

    def test_hr_photo_and_department_change_are_labeled(self):
        with self._patch_face([0.4] * 128):
            self.employee.write({"image_1920": TINY_JPEG_B64})
        photo = self.employee.attendance_face_enrollment_id
        self.assertEqual(photo.source, "hr_photo")
        photo_embedding = photo.sudo().embedding
        other = self.env["hr.department"].create({
            "name": "Other Lot",
            "company_id": self.company.id,
        })
        with self._patch_face([0.5] * 128):
            self.employee.write({"department_id": other.id})
        moved = self.employee.attendance_face_enrollment_id
        self.assertEqual(moved.source, "department_change")
        self.assertEqual(moved.previous_enrollment_id, photo)
        self.assertEqual(photo.sudo().embedding, photo_embedding)

    def test_register_button_appends_a_row(self):
        with self._patch_face([0.6] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        first = self.employee.attendance_face_enrollment_id
        with self._patch_face([0.7] * 128):
            self.employee.action_register_attendance_face()
        registered = self.employee.attendance_face_enrollment_id
        self.assertEqual(registered.source, "register_button")
        self.assertEqual(registered.previous_enrollment_id, first)
        self.assertNotEqual(registered.sudo().embedding, first.sudo().embedding)

    def test_legacy_face_is_copied_before_the_first_change(self):
        packed = packing_embedding([0.15] * 128)
        self.employee.with_context(skip_attendance_face_embed=True).sudo().write({
            "attendance_face_image": TINY_JPEG_B64,
            "attendance_face_embedding": packed,
            "attendance_face_enrolled_at": fields.Datetime.now(),
        })
        self.assertFalse(self.employee.attendance_face_enrollment_id)
        with self._patch_face([0.8] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        current = self.employee.attendance_face_enrollment_id
        baseline = current.previous_enrollment_id
        self.assertEqual(baseline.source, "already_enrolled")
        self.assertFalse(baseline.user_id)
        self.assertTrue(baseline.sudo().embedding)
        self.assertNotEqual(current.sudo().embedding, baseline.sudo().embedding)

    def test_failed_hr_photo_does_not_drop_the_previous_vector(self):
        with self._patch_face([0.25] * 128):
            self.employee.write({"image_1920": TINY_JPEG_B64})
        kept = self.employee.attendance_face_enrollment_id
        embedding = kept.sudo().embedding
        with patch(
            "odoo.addons.hr_attendance_portal.models.face_pipeline.process_face",
            return_value={
                "unavailable": False,
                "face_count": 0,
                "quality_reason": "no_face",
                "embedding": False,
            },
        ):
            self.employee.write({"image_1920": TINY_JPEG_B64})
        self.assertFalse(self.employee.attendance_face_is_enrolled)
        failed = self.employee.attendance_face_enrollment_id
        self.assertEqual(failed.source, "hr_photo")
        self.assertEqual(failed.previous_enrollment_id, kept)
        self.assertFalse(failed.sudo().embedding)
        self.assertTrue(failed.note)
        self.assertEqual(kept.sudo().embedding, embedding)

    def test_officer_cannot_rewrite_a_punch_event_or_photo(self):
        with self._patch_face([0.35] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        _, token = self._issue_token()
        self._register(token, "check_in", request_id="face-lock-in")
        event = self.env["hr.attendance.event"].search([("request_id", "=", "face-lock-in")])
        attendance = event.attendance_id
        with self.assertRaises(UserError):
            event.with_user(self.officer).write({"face_cosine": 0.01})
        with self.assertRaises(UserError):
            event.sudo().write({"face_image": False})
        event.with_user(self.officer).write({"review_note": "Checked"})
        self.assertEqual(event.review_note, "Checked")
        with self.assertRaises(UserError):
            attendance.with_user(self.officer).write({"in_face_image": TINY_JPEG_B64})
        with self.assertRaises(UserError):
            attendance.sudo().write({"in_face_image": False})
        self.assertTrue(attendance.with_context(bin_size=False).in_face_image)

    def test_officer_cannot_read_history_embedding(self):
        with self._patch_face([0.45] * 128):
            self.employee.write({"attendance_face_image": TINY_JPEG_B64})
        row = self.employee.attendance_face_enrollment_id
        image = row.with_user(self.officer).read(["image"])
        self.assertTrue(image[0]["image"])
        try:
            data = row.with_user(self.officer).read(["embedding"])
        except AccessError:
            return
        self.assertFalse(data[0].get("embedding"))
