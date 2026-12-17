# -*- coding: utf-8 -*-

import ast
import base64
import hmac
import logging
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from passlib.context import CryptContext

_logger = logging.getLogger(__name__)


def _attendance_view_tree(arch):
    from lxml import etree
    if hasattr(arch, "xpath"):
        return arch, True
    return etree.fromstring(arch.encode() if isinstance(arch, str) else arch), False


def _attendance_view_result(tree, is_element):
    from lxml import etree
    if is_element:
        return tree
    return etree.tostring(tree, encoding="unicode")


def _attendance_remove_node(node):
    parent = node.getparent()
    if parent is not None:
        parent.remove(node)


def _attendance_prune_empty(tree):
    punctuation = {"", ",", ".", ":", "-"}
    changed = True
    while changed:
        changed = False
        for node in list(tree.iter()):
            if not isinstance(node.tag, str) or node.tag not in ("span", "div", "group"):
                continue
            if len(node):
                continue
            text = "".join(node.itertext()).strip()
            if node.tag == "div" and text not in punctuation:
                continue
            if node.tag == "span" and text:
                continue
            if node.tag == "group" and text:
                continue
            _attendance_remove_node(node)
            changed = True


def _attendance_remove_field(tree, name):
    for node in list(tree.xpath("//field[@name='%s']" % name)):
        parent = node.getparent()
        if parent is not None and parent.tag == "span" and len(parent) == 1:
            _attendance_remove_node(parent)
        else:
            _attendance_remove_node(node)
    for label in list(tree.xpath("//label[@for='%s']" % name)):
        _attendance_remove_node(label)


def _attendance_strip_modifiers(tree, hidden_fields):
    if not hidden_fields:
        return
    pattern = re.compile(
        r"\b(?:%s)\b"
        % "|".join(re.escape(name) for name in sorted(hidden_fields, key=len, reverse=True))
    )
    for node in tree.iter():
        if not isinstance(node.tag, str):
            continue
        for attr in ("invisible", "column_invisible", "readonly", "required"):
            value = node.get(attr)
            if value and pattern.search(value):
                node.attrib.pop(attr, None)

PIN_CRYPT_CONTEXT = CryptContext(
    schemes=["pbkdf2_sha512"],
    deprecated="auto",
    pbkdf2_sha512__rounds=120000,
)


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    def _attendance_captain_keeps_private_profile(self, access_uid=None):
        """Captains open the same employee form as the Employees menu.

        Stock HR sends every non-officer to hr.employee.public. A captain can
        read the private record, including a visitor who punched at their site,
        but the public profile is outside that scope.
        """
        user = self.env.user
        if access_uid:
            user = self.env["res.users"].browse(access_uid).sudo()
        return user.has_group("hr_attendance_portal.group_hr_attendance_site_captain")

    def _attendance_captain_blocks_employee_form(self, access_uid=None):
        user = self.env.user
        if access_uid:
            user = self.env["res.users"].browse(access_uid).sudo()
        return user._is_attendance_captain_only()

    @api.model
    def _attendance_captain_disable_open(self, arch):
        """Keep the employee name visible, but do not open the employee form."""
        if not arch or not self.env.user._is_attendance_captain_only():
            return arch
        from lxml import etree
        tree = etree.fromstring(arch.encode() if isinstance(arch, str) else arch)
        for node in tree.xpath("//field[@name='employee_id']"):
            node.set("options", "{'no_open': True}")
        return etree.tostring(tree, encoding="unicode")

    @api.model
    def _attendance_punch_photo_mode(self):
        """Return full (Settings), preview (captain-only) or hidden (HR/officer)."""
        if self.env.su:
            return "full"
        user = self.env.user
        if user.has_group("base.group_system"):
            return "full"
        if user._is_attendance_captain_only():
            return "preview"
        return "hidden"

    @api.model
    def _attendance_can_view_full_punch_photos(self):
        return self._attendance_punch_photo_mode() == "full"

    @api.model
    def _attendance_restrict_punch_photos(self, arch, field_map):
        """Swap or remove punch photos in views according to the user scope.

        Settings administrators keep the full photos; department captains see
        only the cropped, non-clickable preview; HR/officer accounts see no
        photo field at all. Field-level groups on the model fields enforce the
        same rule for RPC reads and /web/image requests.
        """
        mode = self._attendance_punch_photo_mode()
        if not arch or mode == "full":
            return arch
        tree, is_element = _attendance_view_tree(arch)
        if mode == "preview":
            for source, target in field_map.items():
                for node in tree.xpath("//field[@name='%s']" % source):
                    options = {}
                    raw_options = node.get("options")
                    if raw_options:
                        try:
                            parsed = ast.literal_eval(raw_options)
                        except (SyntaxError, ValueError):
                            parsed = {}
                        if isinstance(parsed, dict):
                            options = parsed
                    options["restricted"] = True
                    node.set("name", target)
                    node.set("options", repr(options))
        else:
            for source in field_map:
                _attendance_remove_field(tree, source)
            _attendance_prune_empty(tree)
        return _attendance_view_result(tree, is_element)

    @api.model
    def _attendance_hide_captain_fields(
        self,
        arch,
        hidden_fields=(),
        hidden_buttons=(),
        remove_chatter=False,
    ):
        """Remove technical/back-office fields from captain-only views."""
        if not arch or self._attendance_punch_photo_mode() != "preview":
            return arch
        tree, is_element = _attendance_view_tree(arch)
        hidden_fields = tuple(hidden_fields)
        for name in hidden_fields:
            _attendance_remove_field(tree, name)
        for name in hidden_buttons:
            for node in list(tree.xpath("//button[@name='%s']" % name)):
                _attendance_remove_node(node)
        if remove_chatter:
            for node in list(tree.xpath("//chatter")):
                _attendance_remove_node(node)
        _attendance_strip_modifiers(tree, hidden_fields)
        _attendance_prune_empty(tree)
        return _attendance_view_result(tree, is_element)

    @api.model
    def _attendance_hide_captain_search(self, arch, hidden_filter_names):
        """Remove technical filters/group-bys from captain-only search views."""
        if not arch or self._attendance_punch_photo_mode() != "preview":
            return arch
        tree, is_element = _attendance_view_tree(arch)
        for name in hidden_filter_names:
            for node in list(tree.xpath("//filter[@name='%s']" % name)):
                _attendance_remove_node(node)
        _attendance_prune_empty(tree)
        return _attendance_view_result(tree, is_element)

    def get_formview_id(self, access_uid=None):
        if self._attendance_captain_keeps_private_profile(access_uid):
            return False
        return super().get_formview_id(access_uid=access_uid)

    def get_formview_action(self, access_uid=None):
        if self._attendance_captain_blocks_employee_form(access_uid):
            raise AccessError(self.env._("You cannot open employee records."))
        action = super().get_formview_action(access_uid=access_uid)
        if self._attendance_captain_keeps_private_profile(access_uid):
            action["res_model"] = "hr.employee"
            action["views"] = [(False, "form")]
        return action

    attendance_portal_enabled = fields.Boolean(
        string="Allow Portal Check-in",
        default=True,
        help="Allow this employee to check in and out from the attendance portal without an Odoo user.",
    )
    attendance_pin_hash = fields.Char(
        groups="base.group_system",
        copy=False,
    )
    attendance_pin_is_set = fields.Boolean(
        compute="_compute_attendance_pin_is_set",
        compute_sudo=True,
        string="Attendance PIN Set",
    )
    attendance_location_ids = fields.Many2many(
        "hr.attendance.location",
        "hr_attendance_location_employee_rel",
        "employee_id",
        "location_id",
        string="Portal Workplaces",
        help="Workplaces this employee may use. Assigned on the workplace form.",
    )
    attendance_face_image = fields.Image(
        string="Enrolled Face",
        max_width=512,
        max_height=512,
        help="Frontal selfie used for attendance face recognition. Do not use a studio ID portrait.",
    )
    attendance_face_embedding = fields.Binary(
        string="Face Embedding",
        attachment=False,
        copy=False,
        groups="base.group_system",
    )
    attendance_face_enrolled_at = fields.Datetime(
        string="Face Enrolled At",
        readonly=True,
        copy=False,
    )
    attendance_face_is_enrolled = fields.Boolean(
        compute="_compute_attendance_face_is_enrolled",
        compute_sudo=True,
        string="Face Enrolled",
    )
    attendance_face_enrollment_id = fields.Many2one(
        "hr.attendance.face.enrollment",
        string="Current Face Enrollment",
        readonly=True,
        copy=False,
        index=True,
    )
    attendance_face_enrollment_ids = fields.One2many(
        "hr.attendance.face.enrollment",
        "employee_id",
        string="Face Enrollment History",
        readonly=True,
        copy=False,
    )

    @api.depends("pin", "attendance_pin_hash")
    def _compute_attendance_pin_is_set(self):
        for employee in self:
            employee.attendance_pin_is_set = bool(employee.sudo().attendance_pin_hash or employee.pin)

    @api.depends("attendance_face_embedding", "attendance_face_enrolled_at")
    def _compute_attendance_face_is_enrolled(self):
        for employee in self:
            employee.attendance_face_is_enrolled = bool(employee.sudo().attendance_face_embedding)

    @api.model
    def _attendance_pin_crypt_context(self):
        return PIN_CRYPT_CONTEXT

    @api.model
    def _hash_attendance_pin(self, pin):
        return self._attendance_pin_crypt_context().hash(pin)

    @api.model
    def _dummy_attendance_pin_hash(self):
        icp = self.env["ir.config_parameter"].sudo()
        hashed = icp.get_param("hr_attendance_portal.dummy_pin_hash")
        if not hashed:
            hashed = self._hash_attendance_pin("00000000")
            icp.set_param("hr_attendance_portal.dummy_pin_hash", hashed)
        return hashed

    def _store_attendance_pin_hash(self, pin):
        hashed = self._hash_attendance_pin(pin) if pin else False
        self.with_context(skip_attendance_pin_hash=True).sudo().write({
            "attendance_pin_hash": hashed,
        })

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("pin") and vals.get("emp_code"):
                pin = self._attendance_pin_from_emp_code(vals["emp_code"])
                if pin:
                    vals["pin"] = pin
        # emp_code may be assigned by hr_employee_kv inside super(); skip the
        # PIN constraint until _ensure_attendance_pin runs immediately after.
        employees = super(
            HrEmployee, self.with_context(skip_attendance_pin_constraint=True)
        ).create(vals_list)
        # PIN from emp_code first so every new employee has an attendance PIN.
        employees._ensure_attendance_pin()
        for employee, vals in zip(employees, vals_list):
            pin = vals.get("pin") or employee.pin
            if pin and not employee.sudo().attendance_pin_hash:
                employee._store_attendance_pin_hash(pin)
            if vals.get("attendance_face_image"):
                employee.with_context(
                    attendance_face_enroll_source="face_image",
                )._enroll_attendance_face(
                    vals.get("attendance_face_image"),
                    replaced={},
                )
        employees.with_context(
            attendance_face_enroll_source="hr_photo",
        )._apply_auto_attendance_setup(sync_face=True)
        return employees

    def write(self, vals):
        vals = dict(vals)
        reset_pin_from_code = False
        if (
            not self.env.context.get("skip_auto_attendance")
            and "pin" in vals
            and not vals.get("pin")
        ):
            # Never leave an employee without a PIN: reset to last 5 digits.
            vals.pop("pin")
            reset_pin_from_code = True
        face_snapshots = {}
        if (
            "attendance_face_image" in vals
            and not self.env.context.get("skip_attendance_face_embed")
        ):
            for employee in self:
                face_snapshots[employee.id] = employee._attendance_face_live_snapshot()
        res = super().write(vals)
        if "attendance_face_image" in vals and not self.env.context.get("skip_attendance_face_embed"):
            lenient = self.env.context.get("attendance_face_enroll_lenient")
            for employee in self:
                employee._enroll_attendance_face(
                    vals.get("attendance_face_image"),
                    raise_on_error=not lenient,
                    replaced=face_snapshots.get(employee.id) or {},
                )
        if not self.env.context.get("skip_attendance_pin_hash") and "pin" in vals:
            pin = vals.get("pin")
            for employee in self:
                employee._store_attendance_pin_hash(pin)
                self.env["hr.attendance.session"].sudo()._revoke_employee(employee)
        if reset_pin_from_code:
            for employee in self:
                derived = employee._attendance_pin_from_emp_code(employee.emp_code)
                if not derived:
                    raise ValidationError(self.env._(
                        "Employee %(name)s needs an employee code with digits so an attendance PIN can be set.",
                        name=employee.name,
                    ))
                employee.with_context(skip_auto_attendance=True).write({"pin": derived})
        elif not self.env.context.get("skip_auto_attendance") and "emp_code" in vals:
            self._ensure_attendance_pin()
        watched = {"department_id", "image_1920", "emp_code"}
        if not self.env.context.get("skip_auto_attendance") and watched.intersection(vals):
            # Re-enroll only when a new HR photo is written; clearing image_1920 must
            # not wipe an existing attendance face enrollment.
            sync_face = bool(vals.get("image_1920")) if "image_1920" in vals else (
                "department_id" in vals
            )
            if "image_1920" in vals and vals.get("image_1920"):
                face_source = "hr_photo"
            elif "department_id" in vals:
                face_source = "department_change"
            else:
                face_source = "hr_photo"
            self.with_context(
                attendance_face_enroll_source=face_source,
            )._apply_auto_attendance_setup(sync_face=sync_face)
        return res

    @api.model
    def _attendance_pin_from_emp_code(self, emp_code):
        """Last five digits of the employee code, padded when the code is shorter."""
        digits = "".join(char for char in (emp_code or "") if char.isdigit())
        if not digits:
            return False
        return digits[-5:].zfill(5)

    def _ensure_attendance_pin(self):
        """Every employee must have an attendance PIN: last 5 digits of emp_code."""
        if self.env.context.get("skip_auto_attendance"):
            return
        for employee in self:
            if employee.pin or employee.sudo().attendance_pin_hash:
                continue
            pin = employee._attendance_pin_from_emp_code(employee.emp_code)
            if pin:
                employee.with_context(skip_auto_attendance=True).write({"pin": pin})
                continue
            if employee.emp_code:
                raise ValidationError(self.env._(
                    "Cannot set an attendance PIN for %(name)s: employee code %(code)s has no digits.",
                    name=employee.name,
                    code=employee.emp_code,
                ))
            raise ValidationError(self.env._(
                "Employee %(name)s needs an employee code so an attendance PIN can be set.",
                name=employee.name,
            ))

    @api.constrains("pin", "attendance_pin_hash", "emp_code", "active")
    def _constrain_attendance_pin_required(self):
        """Active employees with an employee code must always have an attendance PIN."""
        if self.env.context.get("skip_attendance_pin_constraint"):
            return
        for employee in self:
            if not employee.active or not employee.emp_code:
                continue
            if employee.pin or employee.sudo().attendance_pin_hash:
                continue
            raise ValidationError(self.env._(
                "Employee %(name)s must have an attendance PIN (last 5 digits of the employee code).",
                name=employee.name,
            ))

    def _apply_auto_attendance_setup(self, sync_face=False):
        """Set the attendance PIN from the employee code and enroll the HR photo.

        A photo that cannot be enrolled does not block saving the employee.
        An attendance PIN already stored on the employee is left unchanged.
        """
        if self.env.context.get("skip_auto_attendance"):
            return
        self._ensure_attendance_pin()
        if not sync_face:
            return
        from .face_detection import is_raster_image

        for employee in self:
            photo = employee.with_context(bin_size=False).image_1920
            # No real photo yet (empty or Odoo's generated SVG avatar): skip.
            if not photo or not is_raster_image(photo):
                continue
            source = self.env.context.get("attendance_face_enroll_source") or "hr_photo"
            employee.with_context(
                skip_auto_attendance=True,
                attendance_face_enroll_lenient=True,
                attendance_face_enroll_source=source,
            ).write({"attendance_face_image": photo})

    def _attendance_face_live_snapshot(self):
        """Photo and vector currently stored, read before they are replaced."""
        self.ensure_one()
        employee = self.sudo().with_context(bin_size=False)
        return {
            "image": employee.attendance_face_image,
            "embedding": employee.attendance_face_embedding,
            "enrolled_at": employee.attendance_face_enrolled_at,
            "enrollment_id": employee.attendance_face_enrollment_id.id,
        }

    def _attendance_face_source_from_context(self):
        source = self.env.context.get("attendance_face_enroll_source")
        if source in ("face_image", "register_button", "hr_photo", "department_change"):
            return source
        return "face_image"

    def _attendance_face_record_history(self, image, embedding, source, replaced, note=False):
        """Append one history row. When this is the first recorded change, keep the previous face too."""
        self.ensure_one()
        History = self.env["hr.attendance.face.enrollment"].sudo()
        replaced = replaced or {}
        previous = History.browse(replaced.get("enrollment_id")).exists()
        if not previous and (replaced.get("image") or replaced.get("embedding")):
            previous = History.create(self._attendance_face_history_vals(
                image=replaced.get("image"),
                embedding=replaced.get("embedding"),
                source="already_enrolled",
                user_id=False,
                changed_at=replaced.get("enrolled_at") or fields.Datetime.now(),
                previous_id=False,
            ))
        return History.create(self._attendance_face_history_vals(
            image=image,
            embedding=embedding,
            source=source,
            user_id=self.env.uid,
            changed_at=fields.Datetime.now(),
            previous_id=previous.id if previous else False,
            note=note,
        ))

    def _attendance_face_history_vals(self, image, embedding, source, user_id, changed_at, previous_id, note=False):
        self.ensure_one()
        return {
            "employee_id": self.id,
            "employee_name": self.name,
            "company_id": self.company_id.id or self.env.company.id,
            "user_id": user_id,
            "changed_at": changed_at,
            "source": source,
            "image": image or False,
            "embedding": embedding or False,
            "previous_enrollment_id": previous_id,
            "note": note or False,
        }

    def _attendance_face_store(self, enrollment, embedding, enrolled_at):
        self.with_context(skip_attendance_face_embed=True).sudo().write({
            "attendance_face_embedding": embedding,
            "attendance_face_enrolled_at": enrolled_at,
            "attendance_face_enrollment_id": enrollment.id,
        })

    def _enroll_attendance_face(self, raw=None, raise_on_error=True, replaced=None, source=None):
        """Detect, align, and store a 1:1 embedding from the enrolled selfie.

        The history row is created before the live embedding is replaced.
        ``replaced`` is the photo and vector from before this write. Pass an
        empty dict when the employee had no prior attendance face.
        """
        self.ensure_one()
        if raw is None:
            raw = self.with_context(bin_size=False).attendance_face_image
        if replaced is None:
            replaced = self._attendance_face_live_snapshot()
        if source is None:
            source = "clear" if not raw else self._attendance_face_source_from_context()
        if not raw:
            enrollment = self._attendance_face_record_history(
                False, False, "clear", replaced,
            )
            self._attendance_face_store(enrollment, False, False)
            return True
        from .face_detection import unwrap_image_bytes
        from .face_pipeline import packing_embedding, process_face

        data = unwrap_image_bytes(raw)

        result = process_face(
            data,
            **self.company_id._attendance_face_gate_config(),
        )
        if result.get("unavailable"):
            message = self.env._(
                "Face recognition is unavailable. Install OpenCV and the SFace model."
            )
            return self._attendance_face_enroll_failed(message, raise_on_error, raw, replaced, source)
        reason = result.get("quality_reason") or False
        if reason:
            message = self.env._(self._attendance_face_enroll_error(reason))
            return self._attendance_face_enroll_failed(message, raise_on_error, raw, replaced, source)
        embedding = result.get("embedding")
        if not embedding:
            message = self.env._("Could not compute a face embedding from this photo.")
            return self._attendance_face_enroll_failed(message, raise_on_error, raw, replaced, source)
        packed = packing_embedding(embedding)
        stored_image = self.with_context(bin_size=False).attendance_face_image
        enrollment = self._attendance_face_record_history(
            stored_image, packed, source, replaced,
        )
        self._attendance_face_store(enrollment, packed, enrollment.changed_at)
        return True

    def _attendance_face_enroll_failed(self, message, raise_on_error, raw=None, replaced=None, source=None):
        if not raise_on_error:
            stored_image = self.with_context(bin_size=False).attendance_face_image if raw else False
            enrollment = self._attendance_face_record_history(
                stored_image,
                False,
                source or self._attendance_face_source_from_context(),
                replaced or {},
                note=message,
            )
            self._attendance_face_store(enrollment, False, False)
        else:
            self.with_context(skip_attendance_face_embed=True).sudo().write({
                "attendance_face_embedding": False,
                "attendance_face_enrolled_at": False,
            })
            raise ValidationError(message)
        _logger.warning(
            "Attendance face was not enrolled for employee %s: %s",
            self.id,
            message,
        )
        if not self.env.context.get("attendance_face_enroll_quiet"):
            self.message_post(body=message)
        return False

    @api.model
    def _attendance_face_enroll_error(self, reason):
        return {
            "no_face": "No face found. Upload a clear frontal selfie taken on a phone, not a studio portrait.",
            "multiple_faces": "The photo shows more than one face. Upload a selfie with only this employee.",
            "face_too_small": "The face is too small. Upload a closer frontal selfie.",
            "face_tilted": "The face is tilted. Upload a photo with the head upright.",
            "face_turned": "The face is turned. Upload a photo looking straight at the camera.",
            "face_too_dark": "The photo is too dark. Take the selfie in better light.",
            "face_masked": "The face is covered by a mask. Remove the mask and take the selfie again.",
            "face_check_unavailable": "Face recognition is unavailable. Install OpenCV and the SFace model.",
        }.get(reason, "The photo is not usable for attendance face enrollment.")

    def action_register_attendance_face(self):
        for employee in self:
            if not employee.attendance_face_image:
                raise ValidationError(self.env._(
                    "Upload a frontal selfie before registering the face."
                ))
            employee.with_context(
                attendance_face_enroll_source="register_button",
            )._enroll_attendance_face(source="register_button")
        return True

    def _attendance_portal_verify_pin(self, pin):
        """Constant-time PIN verification. Never logs or returns the PIN."""
        self.ensure_one()
        submitted = pin or ""
        hashed = self.sudo().attendance_pin_hash
        if hashed:
            try:
                valid, new_hash = self._attendance_pin_crypt_context().verify_and_update(
                    submitted, hashed
                )
            except (ValueError, TypeError):
                valid, new_hash = False, None
            if valid and new_hash:
                self.with_context(skip_attendance_pin_hash=True).sudo().write({
                    "attendance_pin_hash": new_hash,
                })
            return bool(valid)

        stored = self.sudo().pin or ""
        if stored and hmac.compare_digest(stored, submitted):
            self._store_attendance_pin_hash(submitted)
            return True
        self._attendance_portal_dummy_verify(submitted)
        return False

    @api.model
    def _attendance_portal_dummy_verify(self, pin):
        try:
            self._attendance_pin_crypt_context().verify(pin or "", self._dummy_attendance_pin_hash())
        except (ValueError, TypeError):
            pass
        return False

    def _attendance_portal_eligible(self):
        self.ensure_one()
        if not self.active:
            return False, "inactive_employee"
        if not self.attendance_portal_enabled:
            return False, "not_eligible"
        if self.departure_date and self.departure_date <= fields.Date.context_today(self):
            return False, "not_eligible"
        if not (self.sudo().attendance_pin_hash or self.sudo().pin):
            return False, "pin_not_set"
        return True, False

    @api.model
    def _attendance_portal_find_by_code(self, employee_code):
        code = (employee_code or "").strip()
        if not code:
            return self.browse()
        domain_code = [("emp_code", "=", code)]
        employee = self.search(domain_code, limit=2)
        if len(employee) == 1:
            return employee
        if len(employee) > 1:
            return self.browse()
        employee = self.search([("barcode", "=", code)], limit=2)
        if len(employee) == 1:
            return employee
        return self.browse()

    def action_archive(self):
        """Pre-close open punches so Odoo 19 hr_attendance archive does not fail.

        Stock ``hr_attendance`` sets ``check_out`` on open attendances when an
        employee is archived. Portal blocks raw punch edits without
        ``attendance_original_punch`` / ``attendance_captain_checkout``.
        """
        open_attendances = self.env["hr.attendance"].sudo().search([
            ("employee_id", "in", self.ids),
            ("check_out", "=", False),
        ])
        if open_attendances:
            now = fields.Datetime.now()
            for attendance in open_attendances:
                checkout = now
                if checkout <= attendance.check_in:
                    checkout = attendance.check_in + timedelta(minutes=1)
                attendance.with_context(attendance_captain_checkout=True).write({
                    "check_out": checkout,
                })
        return super().action_archive()

    def _attendance_action_change(self, geo_information=None):
        """Mark the stock check-in/out write as the original punch.

        Later edits of those timestamps are rejected. The portal and kiosk
        both go through this method.

        Odoo 19 replaced in_city/in_country_name with in_location. The stock
        helper writes in_<key> for every geo key, so drop unknown keys and
        map the old city/country pair onto location.
        """
        return super(
            HrEmployee, self.with_context(attendance_original_punch=True)
        )._attendance_action_change(self._portal_geo_information(geo_information))

    def _portal_geo_information(self, geo_information):
        if not geo_information:
            return geo_information
        geo = dict(geo_information)
        if "location" not in geo:
            location = ", ".join(
                part for part in (geo.pop("city", None), geo.pop("country_name", None)) if part
            )
            if location:
                geo["location"] = location
        Attendance = self.env["hr.attendance"]
        return {
            key: value
            for key, value in geo.items()
            if ("in_%s" % key) in Attendance._fields
        }
