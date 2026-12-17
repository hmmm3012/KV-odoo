# -*- coding: utf-8 -*-

import ast
import base64
import io

from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from PIL import Image, ImageDraw

from ..models.attendance_photo_preview import (
    PREVIEW_MAX_SIZE,
    captain_photo_preview,
)
from .common import AttendancePortalMixin


def _sample_jpeg():
    image = Image.new("RGB", (800, 600), (220, 30, 30))
    draw = ImageDraw.Draw(image)
    # A blue frame stays outside the 60% central crop.
    draw.rectangle((0, 0, 799, 599), outline=(20, 20, 220), width=120)
    draw.rectangle((300, 220, 500, 380), fill=(30, 200, 60))
    stream = io.BytesIO()
    image.save(stream, format="JPEG", quality=95)
    return base64.b64encode(stream.getvalue())


def _root(arch):
    if hasattr(arch, "xpath"):
        return arch
    return etree.fromstring(arch.encode() if isinstance(arch, str) else arch)


@tagged("post_install", "-at_install")
class TestCaptainUiPrivacy(AttendancePortalMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.photo = _sample_jpeg()
        cls.captain = new_test_user(
            cls.env,
            login="portal_ui_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.department
        cls.officer = new_test_user(
            cls.env,
            login="portal_ui_officer",
            groups="hr_attendance.group_hr_attendance_officer,hr.group_hr_user",
        )
        cls.employee.attendance_manager_id = cls.officer.id
        cls.admin = cls.env.ref("base.user_admin")
        cls.attendance = cls.env["hr.attendance"].create({
            "employee_id": cls.employee.id,
            "check_in": "2026-12-15 01:00:00",
            "in_face_image": cls.photo,
            "out_face_image": cls.photo,
        })
        cls.event = cls.env["hr.attendance.event"].create({
            "employee_id": cls.employee.id,
            "attendance_id": cls.attendance.id,
            "event_type": "check_in",
            "result": "success",
            "source": "personal_web",
            "face_image": cls.photo,
        })

    def _attendance_view(self, user, view_id, view_type="form"):
        return _root(
            self.env["hr.attendance"].with_user(user).get_view(
                view_id=view_id, view_type=view_type
            )["arch"]
        )

    def _event_view(self, user, view_id, view_type="form"):
        return _root(
            self.env["hr.attendance.event"].with_user(user).get_view(
                view_id=view_id, view_type=view_type
            )["arch"]
        )

    def test_captain_views_use_restricted_preview(self):
        attendance_form = self.env.ref(
            "hr_attendance_portal.view_hr_attendance_form_captain"
        )
        root = self._attendance_view(self.captain, attendance_form.id)
        names = root.xpath("//field/@name")
        self.assertNotIn("in_face_image", names)
        self.assertNotIn("out_face_image", names)
        self.assertIn("in_face_image_preview", names)
        self.assertIn("out_face_image_preview", names)
        for field_name in ("in_face_image_preview", "out_face_image_preview"):
            options = root.xpath("//field[@name='%s']" % field_name)[0].get("options")
            self.assertTrue(ast.literal_eval(options)["restricted"])

        event_form = self.env.ref("hr_attendance_portal.view_hr_attendance_event_form")
        event_root = self._event_view(self.captain, event_form.id)
        event_names = event_root.xpath("//field/@name")
        self.assertNotIn("face_image", event_names)
        self.assertIn("face_image_preview", event_names)
        options = event_root.xpath("//field[@name='face_image_preview']")[0].get("options")
        self.assertTrue(ast.literal_eval(options)["restricted"])

        # HR/officer accounts must not see even the preview photo.
        officer_root = self._attendance_view(self.officer, attendance_form.id)
        officer_names = officer_root.xpath("//field/@name")
        self.assertNotIn("in_face_image", officer_names)
        self.assertNotIn("in_face_image_preview", officer_names)
        self.assertNotIn("out_face_image", officer_names)
        self.assertNotIn("out_face_image_preview", officer_names)
        officer_event_root = self._event_view(self.officer, event_form.id)
        officer_event_names = officer_event_root.xpath("//field/@name")
        self.assertNotIn("face_image", officer_event_names)
        self.assertNotIn("face_image_preview", officer_event_names)

        # Settings administrators still get the full, clickable photo.
        admin_root = self._attendance_view(self.admin, attendance_form.id)
        admin_names = admin_root.xpath("//field/@name")
        self.assertIn("in_face_image", admin_names)
        self.assertNotIn("in_face_image_preview", admin_names)
        admin_event_root = self._event_view(self.admin, event_form.id)
        admin_event_names = admin_event_root.xpath("//field/@name")
        self.assertIn("face_image", admin_event_names)
        self.assertNotIn("face_image_preview", admin_event_names)

    def test_captain_views_hide_technical_fields(self):
        attendance_form = self.env.ref(
            "hr_attendance_portal.view_hr_attendance_form_captain"
        )
        root = self._attendance_view(self.captain, attendance_form.id)
        names = set(root.xpath("//field/@name"))
        for hidden in (
            "in_ip_address",
            "in_browser",
            "in_mode",
            "out_ip_address",
            "out_browser",
            "out_mode",
            "in_face_detected",
            "out_face_detected",
            "portal_suspected_script",
            "in_gps_accuracy",
            "out_gps_accuracy",
            "in_latitude",
            "in_longitude",
            "out_latitude",
            "out_longitude",
            "in_location",
            "out_location",
            "in_department_id",
            "out_department_id",
            "validating_department_id",
            "validating_department_manual_id",
        ):
            self.assertNotIn(hidden, names, hidden)
        self.assertNotIn("action_in_attendance_maps", root.xpath("//button/@name"))
        self.assertNotIn("action_out_attendance_maps", root.xpath("//button/@name"))
        self.assertFalse(root.xpath("//chatter"))
        self.assertIn("in_location_id", names)
        self.assertIn("out_location_id", names)
        self.assertIn("recognized_regular_hours", names)
        self.assertIn("overtime_state", names)
        self.assertFalse(root.xpath("//group[not(*)]"))

        captain_list = self.env.ref(
            "hr_attendance_portal.view_attendance_tree_captain"
        )
        list_root = self._attendance_view(self.captain, captain_list.id, "list")
        list_names = set(list_root.xpath("//field/@name"))
        for hidden in (
            "raw_elapsed_hours",
            "portal_review_status",
            "portal_suspected_script",
            "captain_visibility_role",
            "in_mode",
            "out_mode",
            "in_latitude",
            "in_longitude",
            "out_latitude",
            "out_longitude",
            "create_uid",
            "write_uid",
            "write_date",
            "in_department_id",
            "out_department_id",
            "validating_department_id",
            "validating_department_manual_id",
            "in_location_id",
            "out_location_id",
        ):
            self.assertNotIn(hidden, list_names, hidden)
        self.assertIn("check_in", list_names)
        self.assertIn("recognized_regular_hours", list_names)

        event_form = self.env.ref("hr_attendance_portal.view_hr_attendance_event_form")
        event_root = self._event_view(self.captain, event_form.id)
        event_names = set(event_root.xpath("//field/@name"))
        for hidden in (
            "department_id",
            "client_channel",
            "suspected_script",
            "client_ua_class",
            "client_signals",
            "user_agent",
            "ip_address",
            "request_id",
            "device_id",
            "latitude",
            "longitude",
            "gps_accuracy",
            "distance_meters",
            "face_count",
            "face_cosine",
            "face_luma",
            "face_mask_score",
            "face_mask_checked",
            "face_check_skipped",
            "face_enrollment_id",
            "reviewed_by",
            "reviewed_at",
            "review_note",
        ):
            self.assertNotIn(hidden, event_names, hidden)
        self.assertIn("employee_id", event_names)
        self.assertIn("failure_reason_code", event_names)
        self.assertIn("location_id", event_names)
        self.assertIn("face_image_preview", event_names)
        self.assertFalse(event_root.xpath("//group[not(*)]"))

        event_list = self.env.ref("hr_attendance_portal.view_hr_attendance_event_list")
        event_list_root = self._event_view(self.captain, event_list.id, "list")
        event_list_names = set(event_list_root.xpath("//field/@name"))
        for hidden in (
            "source",
            "client_channel",
            "department_id",
            "suspected_script",
            "client_ua_class",
            "face_count",
            "face_cosine",
            "face_luma",
            "face_mask_score",
            "face_mask_checked",
            "face_check_skipped",
            "face_enrollment_id",
            "gps_accuracy",
            "distance_meters",
            "ip_address",
        ):
            self.assertNotIn(hidden, event_list_names, hidden)
        self.assertIn("employee_id", event_list_names)
        self.assertIn("result", event_list_names)
        self.assertIn("review_status", event_list_names)

        # HR/officer keeps the non-photo fields unchanged.
        officer_root = self._attendance_view(self.officer, attendance_form.id)
        officer_names = set(officer_root.xpath("//field/@name"))
        self.assertIn("in_ip_address", officer_names)
        self.assertIn("in_face_detected", officer_names)
        officer_event_root = self._event_view(self.officer, event_form.id)
        officer_event_names = set(officer_event_root.xpath("//field/@name"))
        self.assertIn("ip_address", officer_event_names)
        self.assertIn("face_cosine", officer_event_names)

    def test_captain_cannot_open_department_form(self):
        with self.assertRaises(AccessError):
            self.department.with_user(self.captain).get_formview_action()
        officer_action = self.department.with_user(self.officer).get_formview_action()
        self.assertEqual(officer_action.get("res_model"), "hr.department")
        admin_action = self.department.with_user(self.admin).get_formview_action()
        self.assertEqual(admin_action.get("res_model"), "hr.department")

    def test_captain_and_hr_photo_read_access(self):
        captain_attendance = self.attendance.with_user(self.captain)
        with self.assertRaises(AccessError):
            captain_attendance.read(["in_face_image"])
        with self.assertRaises(AccessError):
            captain_attendance.read(["out_face_image"])
        preview = captain_attendance.read(["in_face_image_preview", "out_face_image_preview"])[0]
        self.assertTrue(preview["in_face_image_preview"])
        self.assertTrue(preview["out_face_image_preview"])
        self.assertNotEqual(preview["in_face_image_preview"], self.photo)

        captain_event = self.event.with_user(self.captain)
        with self.assertRaises(AccessError):
            captain_event.read(["face_image"])
        event_preview = captain_event.read(["face_image_preview"])[0]
        self.assertTrue(event_preview["face_image_preview"])
        self.assertNotEqual(event_preview["face_image_preview"], self.photo)

        # HR/officer cannot read full photos or previews.
        officer_attendance = self.attendance.with_user(self.officer)
        for field_name in (
            "in_face_image",
            "out_face_image",
            "in_face_image_preview",
            "out_face_image_preview",
        ):
            with self.assertRaises(AccessError, msg=field_name):
                officer_attendance.read([field_name])
        officer_event = self.event.with_user(self.officer)
        for field_name in ("face_image", "face_image_preview"):
            with self.assertRaises(AccessError, msg=field_name):
                officer_event.read([field_name])

        # Settings administrator still reads the full photo.
        admin_attendance = self.attendance.with_user(self.admin).read(["in_face_image"])[0]
        self.assertEqual(admin_attendance["in_face_image"], self.photo)
        admin_event = self.event.with_user(self.admin).read(["face_image"])[0]
        self.assertEqual(admin_event["face_image"], self.photo)

    def test_captain_photo_preview_crops_center_and_limits_size(self):
        preview = captain_photo_preview(self.photo)
        self.assertTrue(preview)
        with Image.open(io.BytesIO(base64.b64decode(preview))) as image:
            self.assertLessEqual(image.width, PREVIEW_MAX_SIZE[0])
            self.assertLessEqual(image.height, PREVIEW_MAX_SIZE[1])
            # Corners come from the red centre area, not the blue outer frame.
            r, g, b = image.convert("RGB").getpixel((2, 2))
            self.assertGreater(r, b)
            self.assertGreater(r, g)
        self.assertFalse(captain_photo_preview(False))
        self.assertFalse(captain_photo_preview("not-a-valid-image"))
