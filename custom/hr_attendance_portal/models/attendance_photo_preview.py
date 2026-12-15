# -*- coding: utf-8 -*-

import base64
import binascii
import io
import logging

from PIL import Image

_logger = logging.getLogger(__name__)

# Only Settings administrators may read the original punch photos. Field-level
# groups enforce the rule for RPC reads and /web/image requests.
FULL_PHOTO_GROUPS = ("base.group_system",)
FULL_PHOTO_GROUPS_SPEC = ",".join(FULL_PHOTO_GROUPS)

# Department captains see only the cropped preview. Pure HR/officer accounts
# fail the group check; HR accounts that also carry the captain group are
# blocked in the model read() override because Odoo field.groups cannot express
# negative groups. Superusers (sudo/env.su) bypass field groups like any field.
PREVIEW_PHOTO_GROUPS_SPEC = (
    "base.group_system,"
    "hr_attendance_portal.group_hr_attendance_site_captain"
)
ATTENDANCE_PHOTO_PREVIEW_FIELDS = frozenset({
    "in_face_image_preview",
    "out_face_image_preview",
})
EVENT_PHOTO_PREVIEW_FIELDS = frozenset({"face_image_preview"})

# Keep a central part of the frame: enough to recognise the person without
# exposing the full background captured by the wide-angle punch photo.
PREVIEW_CROP_RATIO = 0.60
PREVIEW_MAX_SIZE = (360, 270)
PREVIEW_JPEG_QUALITY = 75


def captain_photo_preview(base64_source):
    """Return a central crop of an attendance photo as base64 JPEG."""
    if not base64_source:
        return False
    try:
        raw = base64.b64decode(base64_source)
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            width, height = image.size
            if width < 1 or height < 1:
                return False
            crop_width = max(1, int(round(width * PREVIEW_CROP_RATIO)))
            crop_height = max(1, int(round(height * PREVIEW_CROP_RATIO)))
            left = (width - crop_width) // 2
            top = (height - crop_height) // 2
            preview = image.crop((left, top, left + crop_width, top + crop_height))
            preview = preview.convert("RGB")
            preview.thumbnail(PREVIEW_MAX_SIZE)
            output = io.BytesIO()
            preview.save(
                output,
                format="JPEG",
                quality=PREVIEW_JPEG_QUALITY,
                optimize=True,
            )
            return base64.b64encode(output.getvalue())
    except (binascii.Error, OSError, ValueError) as exc:
        _logger.warning("Attendance photo preview skipped: %s", exc)
        return False
