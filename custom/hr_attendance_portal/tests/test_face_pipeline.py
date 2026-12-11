# -*- coding: utf-8 -*-

import base64
import math
import os

from odoo.tests.common import TransactionCase, tagged

from .common import TINY_JPEG_B64


@tagged("post_install", "-at_install")
class TestFacePipeline(TransactionCase):
    def _require_numpy(self):
        try:
            import numpy as np
            return np
        except ImportError:
            self.skipTest("numpy is not installed")

    def _blank_image(self, height=480, width=640):
        np = self._require_numpy()
        return np.zeros((height, width, 3), dtype=np.uint8)

    def _face(self, w=200, h=200, re=(220, 180), le=(300, 180), nose=(260, 210), score=0.95):
        np = self._require_numpy()
        return np.array([
            160, 80, w, h,
            re[0], re[1], le[0], le[1],
            nose[0], nose[1],
            230, 250, 290, 250,
            score,
        ], dtype=np.float32)

    def test_quality_rejects_tiny_tilted_and_turned_faces(self):
        from odoo.addons.hr_attendance_portal.models.face_pipeline import evaluate_quality

        image = self._blank_image()
        self.assertEqual(evaluate_quality(image, self._face(w=40, h=40)), "face_too_small")
        self.assertEqual(
            evaluate_quality(image, self._face(re=(220, 140), le=(300, 220), nose=(260, 180))),
            "face_tilted",
        )
        self.assertEqual(
            evaluate_quality(image, self._face(nose=(220, 180))),
            "face_turned",
        )
        self.assertFalse(evaluate_quality(image, self._face()))

    def test_dark_and_masked_are_recapture_reasons(self):
        from odoo.addons.hr_attendance_portal.models.face_pipeline import QUALITY_RECAPTURE

        self.assertIn("face_too_dark", QUALITY_RECAPTURE)
        self.assertIn("face_masked", QUALITY_RECAPTURE)

    def test_cosine_bands_and_packing(self):
        from odoo.addons.hr_attendance_portal.models.face_pipeline import (
            compare_embeddings,
            cosine_similarity,
            packing_embedding,
            unpack_embedding,
        )

        same = [1.0] + [0.0] * 127
        other = [0.0, 1.0] + [0.0] * 126
        self.assertAlmostEqual(cosine_similarity(same, same), 1.0)
        self.assertAlmostEqual(cosine_similarity(same, other), 0.0)

        score, reason, force = compare_embeddings(same, same)
        self.assertGreaterEqual(score, 0.45)
        self.assertFalse(reason)
        self.assertFalse(force)

        mid = [0.36, math.sqrt(1.0 - 0.36 ** 2)] + [0.0] * 126
        score, reason, force = compare_embeddings(same, mid)
        self.assertAlmostEqual(score, 0.36, places=2)
        self.assertEqual(reason, "face_mismatch")
        self.assertFalse(force)

        low = [0.1, math.sqrt(1.0 - 0.1 ** 2)] + [0.0] * 126
        score, reason, force = compare_embeddings(same, low)
        self.assertEqual(reason, "face_low_match")
        self.assertTrue(force)

        unpacked = unpack_embedding(packing_embedding(same))
        self.assertEqual(len(unpacked), 128)
        self.assertAlmostEqual(unpacked[0], 1.0)

    def test_cosine_thresholds_are_configurable(self):
        from odoo.addons.hr_attendance_portal.models.face_pipeline import compare_embeddings

        same = [1.0] + [0.0] * 127
        at36 = [0.36, math.sqrt(1.0 - 0.36**2)] + [0.0] * 126
        # Default review band (0.30): 36% is a mismatch but still recorded.
        _score, reason, force = compare_embeddings(same, at36)
        self.assertEqual(reason, "face_mismatch")
        self.assertFalse(force)
        # Raised review threshold (0.40): 36% must retake, no punch.
        _score, reason, force = compare_embeddings(same, at36, accept=0.45, review=0.40)
        self.assertEqual(reason, "face_low_match")
        self.assertTrue(force)
        # Between review and accept: HR verification, punch still recorded.
        at42 = [0.42, math.sqrt(1.0 - 0.42**2)] + [0.0] * 126
        _score, reason, force = compare_embeddings(same, at42, accept=0.45, review=0.40)
        self.assertEqual(reason, "face_mismatch")
        self.assertFalse(force)
        # At/above accept: clean pass without review.
        _score, reason, force = compare_embeddings(same, same, accept=0.45, review=0.40)
        self.assertFalse(reason)
        self.assertFalse(force)

    def test_gate_config_keys_are_accepted_by_analyze(self):
        """Contract: every gate_config key must be accepted by _analyze_face_image."""
        portal = self.env["hr.attendance.portal"]
        for company in self.env["res.company"].search([]):
            gate = company._attendance_face_gate_config()
            analyzed = portal._analyze_face_image(b"", **gate)
            self.assertIn("unavailable", analyzed)

    def test_gate_config_keys_are_accepted_by_process_face(self):
        """Contract: process_face accepts the full shared gate_config dict."""
        from odoo.addons.hr_attendance_portal.models.face_pipeline import process_face

        for company in self.env["res.company"].search([]):
            gate = company._attendance_face_gate_config()
            result = process_face(b"", **gate)
            self.assertIn("unavailable", result)

    def test_employee_face_image_save_accepts_full_gate_config(self):
        """Regression: saving an employee photo must not fail on gate_config keys.

        The employee enrollment path splats _attendance_face_gate_config()
        straight into process_face(); before the fix the cosine keys raised
        TypeError and HR could not save or upload a profile photo.
        """
        employee = self.env["hr.employee"].create({
            "name": "Face Enroll Gate Regression",
            "company_id": self.env.company.id,
        })
        # Image fields expect base64 on write; the enrollment path unwraps it.
        photo = base64.b64encode(base64.b64decode(TINY_JPEG_B64))
        employee.with_context(attendance_face_enroll_lenient=True).write({
            "attendance_face_image": photo,
        })
        self.assertTrue(employee.attendance_face_image)

    def test_punch_face_accepts_full_gate_config(self):
        """Regression: gate_config cosine keys must not break punch analysis."""
        employee = self.env["hr.employee"].create({
            "name": "Face Gate Regression",
            "company_id": self.env.company.id,
        })
        photo = base64.b64decode(TINY_JPEG_B64)
        result = self.env["hr.attendance.portal"]._process_punch_face(photo, employee)
        self.assertIn("cosine", result)
        self.assertNotEqual(result.get("verify_reason"), "cosine_accept")

    def test_unwraps_odoo_binary_base64_cache_bytes(self):
        from odoo.addons.hr_attendance_portal.models.face_detection import (
            _decode_image,
            unwrap_image_bytes,
        )

        jpeg = base64.b64decode(TINY_JPEG_B64)
        self.assertTrue(unwrap_image_bytes(jpeg).startswith(b"\xff\xd8\xff"))
        self.assertTrue(unwrap_image_bytes(TINY_JPEG_B64).startswith(b"\xff\xd8\xff"))
        self.assertTrue(unwrap_image_bytes(TINY_JPEG_B64.encode()).startswith(b"\xff\xd8\xff"))
        image = _decode_image(TINY_JPEG_B64.encode())
        self.assertIsNotNone(image)
        self.assertEqual(len(image.shape), 3)

    def test_detect_image_is_capped_at_512(self):
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("opencv-python-headless is not installed")
        np = self._require_numpy()
        from odoo.addons.hr_attendance_portal.models.face_detection import (
            DETECT_MAX_SIDE,
            _image_for_detect,
        )

        large = np.zeros((1200, 1600, 3), dtype=np.uint8)
        resized = _image_for_detect(large)
        self.assertLessEqual(max(resized.shape[:2]), DETECT_MAX_SIDE)
        small = np.zeros((240, 320, 3), dtype=np.uint8)
        self.assertIs(_image_for_detect(small), small)

    def test_lighting_rejects_dark_face_and_accepts_normal_face(self):
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("opencv-python-headless is not installed")
        np = self._require_numpy()
        from odoo.addons.hr_attendance_portal.models.face_pipeline import evaluate_lighting

        face = self._face()
        dark = np.full((480, 640, 3), 20, dtype=np.uint8)
        luma, too_dark = evaluate_lighting(dark, face, 45)
        self.assertLess(luma, 45)
        self.assertTrue(too_dark)

        normal = np.full((480, 640, 3), 140, dtype=np.uint8)
        luma, too_dark = evaluate_lighting(normal, face, 45)
        self.assertGreaterEqual(luma, 45)
        self.assertFalse(too_dark)

    def test_crop_face_box_clamps_to_image(self):
        np = self._require_numpy()
        from odoo.addons.hr_attendance_portal.models.face_pipeline import crop_face_box

        image = np.zeros((100, 120, 3), dtype=np.uint8)
        face = self._face(w=200, h=200)
        crop = crop_face_box(image, face, margin=0.5)
        self.assertLessEqual(crop.shape[0], 100)
        self.assertLessEqual(crop.shape[1], 120)

    def test_mask_classifier_uses_nhwc_rgb_input(self):
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("opencv-python-headless is not installed")
        np = self._require_numpy()
        from odoo.addons.hr_attendance_portal.models import face_pipeline

        class FakeNet:
            def __init__(self):
                self.blob = None

            def setInput(self, blob):
                self.blob = blob

            def forward(self):
                return np.asarray([[0.9, 0.1]], dtype=np.float32)

        fake = FakeNet()
        image = np.full((480, 640, 3), 120, dtype=np.uint8)
        previous_net = face_pipeline._mask_net
        previous_failed = face_pipeline._mask_failed
        face_pipeline._mask_net = fake
        face_pipeline._mask_failed = False
        try:
            score = face_pipeline.classify_mask(image, self._face())
        finally:
            face_pipeline._mask_net = previous_net
            face_pipeline._mask_failed = previous_failed
        self.assertAlmostEqual(score, 0.9, places=5)
        self.assertEqual(fake.blob.shape, (1, 224, 224, 3))

    def test_mask_classifier_fails_open_when_model_is_missing(self):
        np = self._require_numpy()
        from odoo.addons.hr_attendance_portal.models import face_pipeline

        previous_net = face_pipeline._mask_net
        previous_failed = face_pipeline._mask_failed
        face_pipeline._mask_net = None
        face_pipeline._mask_failed = True
        try:
            score = face_pipeline.classify_mask(
                np.full((480, 640, 3), 120, dtype=np.uint8),
                self._face(),
            )
        finally:
            face_pipeline._mask_net = previous_net
            face_pipeline._mask_failed = previous_failed
        self.assertIsNone(score)

    def test_mask_model_loads_with_nhwc_input(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("opencv-python-headless is not installed")
        from odoo.addons.hr_attendance_portal.models.face_pipeline import (
            MASK_INPUT_SIZE,
            mask_model_path,
        )

        path = mask_model_path()
        if not os.path.isfile(path):
            self.skipTest("mask classifier model is not present")
        net = cv2.dnn.readNetFromONNX(path)
        blob = self._require_numpy().zeros(
            (1, MASK_INPUT_SIZE, MASK_INPUT_SIZE, 3),
            dtype=self._require_numpy().float32,
        )
        net.setInput(blob)
        output = net.forward()
        self.assertEqual(output.shape, (1, 2))

    def test_blank_jpeg_has_no_face(self):
        from odoo.addons.hr_attendance_portal.models.face_pipeline import process_face

        result = process_face(base64.b64decode(TINY_JPEG_B64))
        if result.get("unavailable"):
            self.skipTest("opencv-python-headless or YuNet is not available")
        self.assertIn(result["quality_reason"], ("no_face", "face_too_small"))
        self.assertFalse(result.get("embedding"))
