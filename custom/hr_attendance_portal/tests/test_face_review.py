# -*- coding: utf-8 -*-

import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import TINY_JPEG_B64


def _face_row(x=100, y=80, w=160, h=160, score=0.95):
    return [x, y, w, h, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, score]


def _analysis(liveness="live", face_outcome="single_face", **overrides):
    result = {
        "decoded": True,
        "face_outcome": face_outcome,
        "liveness_outcome": liveness if face_outcome == "single_face" else False,
        "face_count": 1 if face_outcome == "single_face" else 0,
        "max_score": 0.99,
        "boxes": [[0.1, 0.1, 0.4, 0.4, 0.99]],
        "image_width": 512,
        "image_height": 384,
        "live_score": 0.95,
        "paper_score": 0.02,
        "screen_score": 0.03,
        "duration_ms": 12.5,
        "error_message": False,
    }
    if liveness == "screen_replay_suspected":
        result.update({"live_score": 0.05, "screen_score": 0.93, "paper_score": 0.02})
    elif liveness == "error":
        result.update({"live_score": None, "screen_score": None, "paper_score": None,
                       "error_message": "anti_spoof_unavailable"})
    result.update(overrides)
    return result


@tagged("post_install", "-at_install")
class TestFaceReviewHelpers(TransactionCase):
    def _np(self):
        try:
            import numpy as np
            return np
        except ImportError:
            self.skipTest("numpy is not installed")

    def test_classify_scores_maps_three_classes(self):
        from odoo.addons.hr_attendance_portal.models.face_liveness import classify_scores

        self.assertEqual(classify_scores(0.02, 0.05, 0.93), "screen_replay_suspected")
        self.assertEqual(classify_scores(0.93, 0.05, 0.02), "print_suspected")
        self.assertEqual(classify_scores(0.02, 0.95, 0.03), "live")
        self.assertEqual(classify_scores(0.20, 0.65, 0.15), "uncertain")
        self.assertEqual(classify_scores(0.10, 0.40, 0.55), "screen_replay_suspected")

    def test_detect_faces_audit_thresholds(self):
        np = self._np()
        from odoo.addons.hr_attendance_portal.models import face_detection

        image = np.zeros((480, 640, 3), dtype=np.uint8)
        rows = [
            np.asarray(_face_row(100, 80, 160, 160, 0.95), dtype=np.float32),
            np.asarray(_face_row(300, 200, 40, 40, 0.80), dtype=np.float32),
            np.asarray(_face_row(10, 10, 10, 10, 0.99), dtype=np.float32),
            np.asarray(_face_row(200, 100, 100, 100, 0.60), dtype=np.float32),
        ]
        with patch.object(face_detection, "_run_yunet", return_value=rows):
            result = face_detection.detect_faces_in_image(image)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["faces"]), 2)
        self.assertAlmostEqual(result["faces"][0]["score"], 0.95)
        self.assertAlmostEqual(result["faces"][1]["score"], 0.80)
        self.assertAlmostEqual(result["faces"][0]["box_norm"][0], 100 / 640)
        self.assertAlmostEqual(result["faces"][1]["box_norm"][2], 40 / 640)

    def test_detect_faces_no_face_and_unreadable(self):
        np = self._np()
        from odoo.addons.hr_attendance_portal.models import face_detection

        image = np.zeros((480, 640, 3), dtype=np.uint8)
        with patch.object(face_detection, "_run_yunet", return_value=[]):
            result = face_detection.detect_faces_in_image(image)
        self.assertTrue(result["available"])
        self.assertEqual(result["faces"], [])

        with patch.object(face_detection, "_decode_image", return_value=None):
            unreadable = face_detection.detect_faces(b"not-an-image")
        self.assertFalse(unreadable["decoded"])
        self.assertEqual(unreadable["faces"], [])

    def test_crop_face_for_pad_respects_image_bounds(self):
        np = self._np()
        from odoo.addons.hr_attendance_portal.models.face_liveness import crop_face_for_pad

        image = np.zeros((480, 640, 3), dtype=np.uint8)
        crop = crop_face_for_pad(image, {"x": 560, "y": 420, "w": 100, "h": 100})
        self.assertIsNotNone(crop)
        self.assertLessEqual(crop.shape[0], 480)
        self.assertLessEqual(crop.shape[1], 640)
        self.assertGreater(crop.shape[0], 0)

    def test_pad_model_loads_and_returns_probabilities(self):
        np = self._np()
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("opencv-python-headless is not installed")
        from odoo.addons.hr_attendance_portal.models import face_liveness

        result = face_liveness.predict_crop(np.zeros((80, 80, 3), dtype=np.uint8))
        self.assertTrue(result["available"], result)
        self.assertEqual(result["outcome"] in ("live", "print_suspected", "screen_replay_suspected", "uncertain"), True)
        total = result["live_score"] + result["screen_score"] + result["paper_score"]
        self.assertAlmostEqual(total, 1.0, places=4)

    def test_analyze_photo_paths(self):
        np = self._np()
        from odoo.addons.hr_attendance_portal.models import face_liveness

        image = np.zeros((480, 640, 3), dtype=np.uint8)
        with patch.object(face_liveness.presence, "_decode_image", return_value=None):
            result = face_liveness.analyze_photo(b"bad")
        self.assertFalse(result["decoded"])
        self.assertEqual(result["face_outcome"], "unreadable")

        with patch.object(face_liveness.presence, "_decode_image", return_value=image), \
                patch.object(face_liveness.presence, "_image_for_detect", return_value=image), \
                patch.object(face_liveness.presence, "detect_faces_in_image", return_value={
                    "available": True, "width": 640, "height": 480, "faces": [],
                }):
            result = face_liveness.analyze_photo(b"empty")
        self.assertEqual(result["face_outcome"], "no_face")
        self.assertFalse(result["liveness_outcome"])

        two_faces = [
            {"x": 10, "y": 10, "w": 100, "h": 100, "score": 0.9, "box_norm": [0, 0, 0.1, 0.1]},
            {"x": 200, "y": 10, "w": 100, "h": 100, "score": 0.8, "box_norm": [0.3, 0, 0.1, 0.1]},
        ]
        with patch.object(face_liveness.presence, "_decode_image", return_value=image), \
                patch.object(face_liveness.presence, "_image_for_detect", return_value=image), \
                patch.object(face_liveness.presence, "detect_faces_in_image", return_value={
                    "available": True, "width": 640, "height": 480, "faces": two_faces,
                }):
            result = face_liveness.analyze_photo(b"two")
        self.assertEqual(result["face_outcome"], "multiple_faces")
        self.assertEqual(result["face_count"], 2)
        self.assertFalse(result["liveness_outcome"])

        one_face = [{"x": 100, "y": 80, "w": 160, "h": 160, "score": 0.95, "box_norm": [0.1, 0.1, 0.25, 0.3]}]
        with patch.object(face_liveness.presence, "_decode_image", return_value=image), \
                patch.object(face_liveness.presence, "_image_for_detect", return_value=image), \
                patch.object(face_liveness.presence, "detect_faces_in_image", return_value={
                    "available": True, "width": 640, "height": 480, "faces": one_face,
                }), \
                patch.object(face_liveness, "classify_face", return_value={
                    "available": True, "live_score": 0.04, "screen_score": 0.94,
                    "paper_score": 0.02, "outcome": "screen_replay_suspected", "error": False,
                }):
            result = face_liveness.analyze_photo(b"one")
        self.assertEqual(result["face_outcome"], "single_face")
        self.assertEqual(result["liveness_outcome"], "screen_replay_suspected")
        self.assertAlmostEqual(result["screen_score"], 0.94)


@tagged("post_install", "-at_install")
class TestFaceReviewBatch(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.company = cls.env.company
        cls.employee = cls.env["hr.employee"].create({
            "name": "Face Review Employee",
            "emp_code": "KV-FR-001",
            "company_id": cls.company.id,
        })
        cls.department = cls.env["hr.department"].create({
            "name": "Face Review Department",
            "company_id": cls.company.id,
        })
        params = cls.env["ir.config_parameter"].sudo()
        params.set_param("hr_attendance_face_review.quiet_start", "")
        params.set_param("hr_attendance_face_review.quiet_end", "")

    def setUp(self):
        super().setUp()
        self.today = fields.Date.context_today(self.env.user)
        # The template DB is cloned from staging and may contain a real active
        # review batch; isolate tests from it inside this rolled-back transaction.
        self.env["hr.attendance.face.review.batch"].sudo().search([
            ("state", "in", ("queued", "running")),
        ]).write({"state": "cancelled"})

    def _create_event(self, *, face_image=TINY_JPEG_B64, result="success", source="personal_web",
                      server_time=None, employee=None, department=None):
        employee = employee or self.employee
        department = department or self.department
        return self.env["hr.attendance.event"].create({
            "employee_id": employee.id,
            "department_id": department.id,
            "event_type": "check_in",
            "result": result,
            "source": source,
            "server_time": server_time or fields.Datetime.now(),
            "request_id": str(uuid.uuid4()),
            "face_image": face_image,
            "face_count": 1 if face_image else 0,
        })

    def _create_batch(self, **overrides):
        values = {
            "company_id": self.company.id,
            "date_from": self.today - timedelta(days=1),
            "date_to": self.today + timedelta(days=1),
            "source_filter": "all",
            "result_filter": "all",
            # The template DB is cloned from staging and may contain real
            # events. Scope every batch to the test employee so counts are
            # deterministic inside this rolled-back transaction.
            "employee_ids": [(6, 0, [self.employee.id])],
        }
        values.update(overrides)
        return self.env["hr.attendance.face.review.batch"].with_user(self.admin).create(values)

    def _start(self, batch):
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            return batch.with_user(self.admin).action_start()

    def test_scope_counts_photos_and_can_start(self):
        event = self._create_event()
        self._create_event(face_image=False)
        batch = self._create_batch()
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            batch.with_user(self.admin).action_preview_count()
            self.assertEqual(batch.total_count, 1)
            batch.with_user(self.admin).action_start()
        self.assertEqual(batch.state, "queued")
        self.assertEqual(batch.total_count, 1)
        self.assertEqual(batch.max_event_id, event.id)
        self.assertTrue(batch.name.startswith("FR/"))

    def test_start_requires_scope_photos(self):
        batch = self._create_batch()
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            with self.assertRaises(UserError):
                batch.with_user(self.admin).action_start()

    def test_start_fails_when_models_unavailable(self):
        self._create_event()
        batch = self._create_batch()
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=False):
            with self.assertRaises(UserError):
                batch.with_user(self.admin).action_start()

    def test_scope_includes_rejected_by_default(self):
        self._create_event(result="rejected")
        self._create_event(result="success")
        batch = self._create_batch()
        self.assertEqual(batch.result_filter, "all")
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            batch.with_user(self.admin).action_preview_count()
        self.assertEqual(batch.total_count, 2)

        rejected_only = self._create_batch(result_filter="rejected")
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            rejected_only.with_user(self.admin).action_preview_count()
        self.assertEqual(rejected_only.total_count, 1)

    def test_process_chunk_creates_line_and_counts(self):
        event = self._create_event(result="rejected")
        batch = self._create_batch()
        self._start(batch)
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo",
                   return_value=_analysis("screen_replay_suspected")):
            batch._process_chunk()
        line = batch.line_ids
        self.assertEqual(len(line), 1)
        self.assertEqual(line.event_id, event)
        self.assertEqual(line.employee_name, self.employee.name)
        self.assertEqual(line.employee_code, self.employee.emp_code)
        self.assertEqual(line.face_outcome, "single_face")
        self.assertEqual(line.liveness_outcome, "screen_replay_suspected")
        self.assertEqual(line.screen_score, 0.93)
        self.assertEqual(line.event_result, "rejected")
        self.assertEqual(line.department_name, self.department.name)
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.processed_count, 1)
        self.assertEqual(batch.count_screen_replay, 1)
        self.assertEqual(batch.last_event_id, event.id)

    def test_process_chunk_handles_no_face_multiple_and_error(self):
        self._create_event()
        self._create_event()
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        results = [
            _analysis(face_outcome="no_face"),
            _analysis(face_outcome="multiple_faces", face_count=2),
            _analysis("error"),
        ]
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo", side_effect=results):
            batch._process_chunk()
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.count_no_face, 1)
        self.assertEqual(batch.count_multiple_faces, 1)
        self.assertEqual(batch.count_error, 1)
        self.assertEqual(batch.processed_count, 3)

    def test_missing_filestore_marks_unreadable_and_continues(self):
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        self.env.invalidate_all()
        from odoo.addons.base.models.ir_attachment import IrAttachment
        with patch.object(IrAttachment, "_file_read", side_effect=FileNotFoundError("missing")):
            batch._process_chunk()
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.processed_count, 1)
        self.assertEqual(batch.count_unreadable, 1)
        line = batch.line_ids
        self.assertEqual(line.face_outcome, "unreadable")
        self.assertEqual(line.error_message, "attachment_file_missing")

    def test_process_chunk_continues_after_analysis_exception(self):
        self._create_event()
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo",
                   side_effect=RuntimeError("boom")):
            batch._process_chunk()
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.processed_count, 2)
        self.assertEqual(batch.count_error, 2)
        self.assertTrue(all(line.face_outcome == "error" for line in batch.line_ids))

    def test_cancel_and_retry(self):
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        batch.with_user(self.admin).action_cancel()
        self.assertEqual(batch.state, "cancelled")
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo", return_value=_analysis("live")):
            batch.with_user(self.admin).action_retry()
            self.assertEqual(batch.state, "queued")
            batch._process_chunk()
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.count_live, 1)

    def test_only_one_active_batch(self):
        self._create_event()
        first = self._create_batch()
        second = self._create_batch()
        self._start(first)
        with patch("odoo.addons.hr_attendance_portal.models.face_detection._get_yunet_detector", return_value=object()), \
                patch("odoo.addons.hr_attendance_portal.models.face_liveness.model_available", return_value=True):
            with self.assertRaises(UserError):
                second.with_user(self.admin).action_start()

    def test_scope_cannot_change_after_start(self):
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        with self.assertRaises(UserError):
            batch.with_user(self.admin).write({"date_from": self.today})

    def test_retry_does_not_duplicate_lines(self):
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo", return_value=_analysis("live")):
            batch._process_chunk()
            self.assertEqual(len(batch.line_ids), 1)
            batch.write({"state": "running", "last_event_id": 0})
            batch._process_chunk()
        self.assertEqual(len(batch.line_ids), 1)
        self.assertEqual(batch.processed_count, 1)
        self.assertEqual(batch.count_live, 1)

    def test_quiet_hours(self):
        batch = self._create_batch()
        self.env["ir.config_parameter"].sudo().set_param("hr_attendance_face_review.quiet_start", "15:45")
        self.env["ir.config_parameter"].sudo().set_param("hr_attendance_face_review.quiet_end", "17:15")
        from odoo.addons.hr_attendance_portal.models.attendance_face_review import REVIEW_TZ
        self.assertTrue(batch._in_quiet_hours(datetime(2026, 12, 15, 16, 0, tzinfo=REVIEW_TZ)))
        self.assertFalse(batch._in_quiet_hours(datetime(2026, 12, 15, 15, 44, tzinfo=REVIEW_TZ)))
        self.assertFalse(batch._in_quiet_hours(datetime(2026, 12, 15, 17, 15, tzinfo=REVIEW_TZ)))
        self.env["ir.config_parameter"].sudo().set_param("hr_attendance_face_review.quiet_start", "")
        self.env["ir.config_parameter"].sudo().set_param("hr_attendance_face_review.quiet_end", "")

    def test_cron_processes_one_chunk(self):
        self._create_event()
        batch = self._create_batch()
        self._start(batch)
        with patch("odoo.addons.hr_attendance_portal.models.face_liveness.analyze_photo", return_value=_analysis("live")):
            self.env["hr.attendance.face.review.batch"]._cron_process_batches()
        self.assertEqual(batch.state, "done")
        self.assertEqual(batch.count_live, 1)


@tagged("post_install", "-at_install")
class TestFaceReviewSecurity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref("base.user_admin")
        cls.settings_admin = new_test_user(
            cls.env,
            login="face_review_settings_admin",
            groups="base.group_system",
        )
        cls.internal_user = new_test_user(
            cls.env,
            login="face_review_internal",
            groups="base.group_user",
        )
        cls.hr_officer = new_test_user(
            cls.env,
            login="face_review_hr_officer",
            groups="base.group_user,hr.group_hr_user",
        )
        cls.hr_manager = new_test_user(
            cls.env,
            login="face_review_hr_manager",
            groups="base.group_user,hr.group_hr_manager",
        )
        cls.attendance_officer = new_test_user(
            cls.env,
            login="face_review_attendance_officer",
            groups="base.group_user,hr_attendance.group_hr_attendance_officer",
        )
        cls.captain = new_test_user(
            cls.env,
            login="face_review_captain",
            groups="base.group_user,hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.company = cls.env.company
        cls.employee = cls.env["hr.employee"].create({
            "name": "Face Review Sec Employee",
            "emp_code": "KV-FR-SEC1",
            "company_id": cls.company.id,
        })
        cls.event = cls.env["hr.attendance.event"].create({
            "employee_id": cls.employee.id,
            "event_type": "check_in",
            "result": "rejected",
            "source": "personal_web",
            "server_time": fields.Datetime.now(),
            "request_id": str(uuid.uuid4()),
            "face_image": TINY_JPEG_B64,
            "face_count": 1,
        })
        today = fields.Date.context_today(cls.env.user)
        cls.batch = cls.env["hr.attendance.face.review.batch"].create({
            "company_id": cls.company.id,
            "date_from": today - timedelta(days=1),
            "date_to": today + timedelta(days=1),
            "result_filter": "all",
        })
        cls.line = cls.env["hr.attendance.face.review.line"].create({
            "batch_id": cls.batch.id,
            "event_id": cls.event.id,
            "employee_id": cls.employee.id,
            "employee_name": cls.employee.name,
            "employee_code": cls.employee.emp_code,
            "event_type": "check_in",
            "source": "personal_web",
            "event_result": "rejected",
            "server_time": fields.Datetime.now(),
            "face_outcome": "single_face",
            "liveness_outcome": "screen_replay_suspected",
            "face_count": 1,
            "screen_score": 0.93,
            "live_score": 0.05,
            "paper_score": 0.02,
            "boxes": [],
        })

    def test_menu_is_admin_only(self):
        menu = self.env.ref("hr_attendance_portal.menu_hr_attendance_face_review")
        admin_visible = self.env["ir.ui.menu"].with_user(self.admin)._visible_menu_ids(debug=False)
        settings_visible = self.env["ir.ui.menu"].with_user(self.settings_admin)._visible_menu_ids(debug=False)
        self.assertIn(menu.id, admin_visible)
        self.assertIn(menu.id, settings_visible)
        for user in (self.internal_user, self.hr_officer, self.hr_manager,
                     self.attendance_officer, self.captain):
            visible = self.env["ir.ui.menu"].with_user(user)._visible_menu_ids(debug=False)
            self.assertNotIn(menu.id, visible, user.login)

    def test_non_admin_roles_cannot_access_batch_or_line(self):
        for user in (self.internal_user, self.hr_officer, self.hr_manager,
                     self.attendance_officer, self.captain):
            with self.assertRaises(AccessError, msg=user.login):
                self.env["hr.attendance.face.review.batch"].with_user(user).search([])
            with self.assertRaises(AccessError, msg=user.login):
                self.env["hr.attendance.face.review.line"].with_user(user).search([])
            with self.assertRaises(AccessError, msg=user.login):
                self.env["hr.attendance.face.review.batch"].with_user(user).create({
                    "company_id": self.company.id,
                    "date_from": self.batch.date_from,
                    "date_to": self.batch.date_to,
                })
            with self.assertRaises(AccessError, msg=user.login):
                self.batch.with_user(user).action_start()

    def test_settings_admin_reads_snapshot_and_photo_without_hr_groups(self):
        self.assertFalse(self.settings_admin.has_group("hr.group_hr_user"))
        line = self.line.with_user(self.settings_admin)
        data = line.read(["employee_name", "liveness_outcome", "photo"])
        self.assertEqual(data[0]["employee_name"], self.employee.name)
        self.assertEqual(data[0]["liveness_outcome"], "screen_replay_suspected")
        self.assertTrue(data[0]["photo"])

    def test_admin_can_mark_checked(self):
        self.line.with_user(self.admin).action_mark_checked()
        self.assertTrue(self.line.checked)
        self.assertEqual(self.line.checked_by, self.admin)
        with self.assertRaises(AccessError):
            self.line.with_user(self.hr_manager).action_mark_checked()
