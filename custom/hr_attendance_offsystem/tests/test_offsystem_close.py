# -*- coding: utf-8 -*-

import base64
from io import BytesIO

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools.misc import file_path

from odoo.addons.hr_attendance_offsystem.models.offsystem_close import (
    EVIDENCE_ATTACHMENT_DESCRIPTION,
)

try:
    from openpyxl import load_workbook
except ImportError:
    load_workbook = None


@tagged("post_install", "-at_install")
class TestHrAttendanceOffsystem(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Offsystem Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "company_id": cls.env.company.id,
        })
        cls.department = cls.env["hr.department"].create({
            "name": "Offsystem Site",
            "company_id": cls.env.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Offsystem Worker",
            "department_id": cls.department.id,
            "emp_code": "KV-OFF-001",
        })
        cls.other_department = cls.env["hr.department"].create({
            "name": "Other Site",
            "company_id": cls.env.company.id,
        })
        cls.other_employee = cls.env["hr.employee"].create({
            "name": "Other Worker",
            "department_id": cls.other_department.id,
            "emp_code": "KV-OFF-002",
        })
        # Use the previous month so the day-10 fixture is always in the past;
        # offsystem closes reject future timestamps.
        cls.month = (fields.Date.today() - relativedelta(months=1)).replace(day=1)
        cls.captain = new_test_user(
            cls.env,
            login="offsystem_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [cls.department.id])],
        })
        cls.attendance_manager = new_test_user(
            cls.env,
            login="offsystem_attendance_manager",
            groups="hr.group_hr_user,hr_attendance.group_hr_attendance_manager",
        )
        cls.hr_user = new_test_user(
            cls.env,
            login="offsystem_hr",
            groups="hr.group_hr_user",
        )

    def _close_vals(self, **extra):
        # Keep the fixture in the hub's month; a hard-coded date goes stale.
        work_date = self.month.replace(day=10)
        check_in = fields.Datetime.to_datetime(f"{work_date} 08:00:00")
        check_out = fields.Datetime.to_datetime(f"{work_date} 17:00:00")
        values = {
            "employee_id": self.employee.id,
            "department_id": self.department.id,
            "check_in": check_in,
            "check_out": check_out,
            "reason": "Quên chấm công trên app",
        }
        values.update(extra)
        return values

    def test_captain_create_close_no_version_access_error(self):
        """Site captain saving chốt công must not read hr.employee.version_id (Odoo 19)."""
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(reason="Ca làm ngoài app — quên chấm"),
        )
        self.assertTrue(close.id)
        self.assertTrue(
            close._employee_in_department(close.employee_id, close.department_id),
        )

    def test_create_close_and_attendance(self):
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        self.assertTrue(close.attendance_id)
        self.assertEqual(close.attendance_id.in_mode, "offsystem_close")
        self.assertGreater(close.regular_hours, 0.0)
        self.assertEqual(close.attendance_id.offsystem_close_id, close)

    def test_create_close_rejects_overlapping_attendance(self):
        vals = self._close_vals()
        self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": vals["check_in"] + relativedelta(hours=1),
            "check_out": vals["check_out"] - relativedelta(hours=1),
        })
        with self.assertRaises(UserError):
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
                self._close_vals()
            )
        self.assertFalse(self.env["hr.attendance.offsystem.close"].search([
            ("employee_id", "=", self.employee.id),
        ]))

    def test_create_close_rejects_when_employee_has_open_attendance(self):
        self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": fields.Datetime.to_datetime(
                f"{self.month.replace(day=9)} 07:00:00"
            ),
        })
        with self.assertRaises(UserError):
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
                self._close_vals()
            )
        self.assertFalse(self.env["hr.attendance.offsystem.close"].search([
            ("employee_id", "=", self.employee.id),
        ]))

    def test_create_close_rejects_denied_attendance_with_guidance(self):
        vals = self._close_vals()
        denied = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": vals["check_in"],
            "check_out": vals["check_out"],
            "in_department_id": self.department.id,
        })
        denied.with_user(self.attendance_manager).action_deny_session("wrong person")
        self.assertEqual(denied.session_state, "denied")
        with self.assertRaises(UserError) as context:
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
                self._close_vals()
            )
        message = str(context.exception)
        self.assertIn("denied attendance", message)
        self.assertIn("0 cell", message)
        self.assertFalse(self.env["hr.attendance.offsystem.close"].search([
            ("employee_id", "=", self.employee.id),
        ]))

    def test_create_close_rejects_zero_hour_short_attendance_with_guidance(self):
        vals = self._close_vals()
        short = self.env["hr.attendance"].create({
            "employee_id": self.employee.id,
            "check_in": vals["check_in"],
            "check_out": vals["check_in"] + relativedelta(minutes=10),
            "in_department_id": self.department.id,
        })
        self.assertEqual(short.payroll_regular_hours, 0)
        with self.assertRaises(UserError) as context:
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
                self._close_vals()
            )
        message = str(context.exception)
        self.assertIn("0-hour attendance", message)
        self.assertIn("0 cell", message)

    def test_denied_close_can_open_undo_deny_and_restore(self):
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        close.action_deny_shift()
        close.invalidate_recordset(["can_undo_deny"])
        self.assertTrue(close.can_undo_deny)
        action = close.action_undo_deny_shift()
        self.assertEqual(action["res_model"], "hr.attendance.hour.wizard")
        self.assertEqual(action["context"]["default_decision_type"], "undo_deny")
        restore_action = close.with_user(self.attendance_manager).action_restore_shift()
        self.assertEqual(restore_action["res_model"], "hr.attendance.hour.wizard")
        self.assertEqual(restore_action["context"]["default_decision_type"], "restore_session")

    def test_hr_can_create_close_for_other_lot_employee(self):
        close = self.env["hr.attendance.offsystem.close"].with_user(self.hr_user).create(
            self._close_vals(
                employee_id=self.other_employee.id,
                department_id=self.department.id,
            )
        )
        self.assertTrue(close.attendance_id)
        self.assertEqual(close.employee_id, self.other_employee)
        self.assertEqual(close.department_id, self.department)
        self.assertEqual(close.attendance_id.in_department_id, self.department)
        self.assertEqual(close.attendance_id.out_department_id, self.department)
        self.assertGreater(close.regular_hours, 0.0)
        self.assertTrue(close.allow_foreign_employee)

    def test_captain_cannot_create_close_for_other_lot_employee(self):
        self.captain.sudo().write({
            "hr_authorized_department_ids": [(6, 0, [self.department.id, self.other_department.id])],
        })
        with self.assertRaisesRegex(UserError, "không thuộc bãi xe"):
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
                self._close_vals(
                    employee_id=self.other_employee.id,
                    department_id=self.department.id,
                )
            )
        self.assertFalse(self.env["hr.attendance"].search([
            ("employee_id", "=", self.other_employee.id),
        ]))

    def test_cross_lot_employee_domain_follows_hr_flag(self):
        form_arch = self.env.ref("hr_attendance_offsystem.view_hr_offsystem_close_form").arch
        self.assertIn("allow_foreign_employee", form_arch)
        self.assertIn(
            "domain=\"[] if allow_foreign_employee else [('department_id', 'child_of', department_id)]\"",
            form_arch,
        )
        Close = self.env["hr.attendance.offsystem.close"]
        self.assertTrue(Close.with_user(self.hr_user).new({}).allow_foreign_employee)
        self.assertFalse(Close.with_user(self.captain).new({}).allow_foreign_employee)

    def test_captain_cannot_create_out_of_scope(self):
        with self.assertRaises(AccessError):
            self.env["hr.attendance.offsystem.close"].with_user(self.captain).create({
                "employee_id": self.other_employee.id,
                "department_id": self.other_department.id,
                "check_in": fields.Datetime.now() - relativedelta(hours=10),
                "check_out": fields.Datetime.now() - relativedelta(hours=1),
                "reason": "Test",
            })

    def test_bm02_template_resolves(self):
        path = file_path(
            "hr_attendance_offsystem/static/BM02-chot-cong-ngoai-template.xlsx",
        )
        self.assertTrue(path)

    def test_export_bm02_columns(self):
        if not load_workbook:
            self.skipTest("openpyxl not installed")
        self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        hub = self.env["hr.attendance.offsystem.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        hub.action_export_bm02()
        # Binary fields return base64 bytes; the /web/content route decodes them.
        content = BytesIO(base64.b64decode(hub.export_file))
        wb = load_workbook(content, data_only=True)
        sheet = wb["BM02"]
        self.assertIn(self.env.company.name or "", sheet.cell(row=1, column=1).value or "")
        self.assertEqual(sheet.cell(row=10, column=2).value, "KV-OFF-001")
        self.assertEqual(sheet.cell(row=10, column=3).value, "Offsystem Worker")
        self.assertGreater(sheet.cell(row=10, column=9).value or 0, 0)
        self.assertEqual(
            sheet.cell(row=10, column=11).value,
            "Quên chấm công trên app",
        )

    def test_hub_lists_month_closes(self):
        self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        hub = self.env["hr.attendance.offsystem.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": fields.Date.to_date("2026-11-01"),
        })
        self.assertEqual(hub.close_count, 1)

    def test_menu_xml_id_exists(self):
        menu = self.env.ref("hr_attendance_offsystem.menu_hr_offsystem_hub")
        self.assertEqual(menu.name, "Chốt công ngoài")

    def test_hr_and_multi_lot_captain_can_open_offsystem_hub(self):
        action = self.env["hr.attendance.offsystem.hub"].with_user(
            self.hr_user
        ).action_open_offsystem_hub()
        hub = self.env["hr.attendance.offsystem.hub"].browse(action["res_id"])
        self.assertTrue(hub.exists())
        self.assertTrue(hub.department_id)
        self.assertTrue(hub.month_date)

        self.captain.sudo().write({
            "hr_authorized_department_ids": [
                (6, 0, [self.department.id, self.other_department.id])
            ],
        })
        action = self.env["hr.attendance.offsystem.hub"].with_user(
            self.captain
        ).action_open_offsystem_hub()
        hub = self.env["hr.attendance.offsystem.hub"].browse(action["res_id"])
        self.assertTrue(hub.exists())
        self.assertIn(hub.department_id, self.department | self.other_department)

    def test_captain_sees_offsystem_menu(self):
        Menu = self.env["ir.ui.menu"].with_user(self.captain)
        offsystem_menu = self.env.ref("hr_attendance_offsystem.menu_hr_offsystem_hub")
        visible = Menu._visible_menu_ids()
        self.assertIn(offsystem_menu.id, visible)

    def test_captain_cannot_unlink(self):
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        with self.assertRaises(AccessError):
            close.with_user(self.captain).unlink()

    def test_saved_close_cannot_be_written(self):
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        reason = close.reason
        check_out = close.check_out
        with self.assertRaises(UserError):
            close.write({"reason": "Đổi lý do sau khi tạo"})
        with self.assertRaises(UserError):
            close.with_user(self.hr_user).write({
                "check_out": fields.Datetime.to_datetime("2026-11-10 18:30:00"),
            })
        self.assertEqual(close.reason, reason)
        self.assertEqual(close.check_out, check_out)
        self.assertEqual(close.attendance_id.check_out, check_out)

    def test_captain_can_adjust_and_deny_linked_shift(self):
        # The fixture sits in the previous month; this test checks delegation
        # to the linked shift, not the captain's edit window.
        self.patch(
            type(self.env["hr.attendance"]),
            "_captain_edit_first_day",
            lambda *args: fields.Date.to_date("2000-01-01"),
        )
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals()
        )
        reason = close.reason
        action = close.action_adjust_hours()
        self.assertEqual(action["res_model"], "hr.attendance.correction.wizard")
        self.assertEqual(action["context"]["default_attendance_id"], close.attendance_id.id)
        close.attendance_id.action_set_recognized_hours(6.0, "Điều chỉnh giờ công")
        self.assertEqual(close.reason, reason)
        self.assertEqual(close.session_state, close.attendance_id.session_state)
        self.assertNotEqual(close.session_state, "denied")
        close_labels = dict(close._fields["session_state"]._description_selection(close.env))
        attendance_labels = dict(
            close.attendance_id._fields["session_state"]._description_selection(close.env)
        )
        self.assertEqual(close_labels, attendance_labels)
        close.action_deny_shift()
        self.assertEqual(close.attendance_id.session_state, "denied")
        self.assertEqual(close.session_state, "denied")
        self.assertEqual(close.reason, reason)

    def test_hub_list_shows_session_state_and_shift_actions(self):
        hub_arch = self.env.ref("hr_attendance_offsystem.view_hr_offsystem_hub_form").arch
        self.assertNotIn("action_open_close", hub_arch)
        self.assertIn("session_state", hub_arch)
        self.assertIn("action_adjust_hours", hub_arch)
        self.assertIn("action_deny_shift", hub_arch)
        self.assertIn("action_undo_deny_shift", hub_arch)
        self.assertIn("action_restore_shift", hub_arch)
        self.assertIn("no_open", hub_arch)
        list_arch = self.env.ref("hr_attendance_offsystem.view_hr_offsystem_close_tree").arch
        self.assertIn("session_state", list_arch)
        self.assertIn("action_undo_deny_shift", list_arch)
        form_arch = self.env.ref("hr_attendance_offsystem.view_hr_offsystem_close_form").arch
        self.assertIn('edit="0"', form_arch)
        self.assertIn("action_restore_shift", form_arch)

    def _make_attachment(self, name, description=False):
        return self.env["ir.attachment"].with_user(self.captain).create({
            "name": name,
            "description": description or False,
            "type": "binary",
            "datas": base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8),
            "mimetype": "image/png",
        })

    def test_evidence_display_lists_note_and_evidence_names(self):
        first = self._make_attachment(
            "evidence-1.png", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        second = self._make_attachment(
            "evidence-2.png", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(
                evidence_note="Ảnh chụp ca làm ngoài app",
                attachment_ids=[(6, 0, [first.id, second.id])],
            )
        )
        first.invalidate_recordset()
        second.invalidate_recordset()
        self.assertEqual(first.res_model, close._name)
        self.assertEqual(first.res_id, close.id)
        self.assertEqual(second.res_model, close._name)
        self.assertEqual(second.res_id, close.id)
        self.assertEqual(
            close._evidence_display(),
            "Ảnh chụp ca làm ngoài app\n"
            "2 ảnh minh chứng: evidence-1.png, evidence-2.png",
        )

    def test_evidence_display_keeps_manual_attachment_text(self):
        manual = self._make_attachment("manual.pdf")
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(
                evidence_note="Ghi chú thủ công",
                attachment_ids=[(6, 0, [manual.id])],
            )
        )
        self.assertEqual(
            close._evidence_display(),
            "Ghi chú thủ công\nCó file đính kèm",
        )
        self.assertNotIn("ảnh minh chứng", close._evidence_display())

    def test_export_bm02_includes_evidence_summary(self):
        if not load_workbook:
            self.skipTest("openpyxl not installed")
        first = self._make_attachment(
            "evidence-1.jpg", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        second = self._make_attachment(
            "evidence-2.jpg", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(
                evidence_note="Ca ngoài app",
                attachment_ids=[(6, 0, [first.id, second.id])],
            )
        )
        hub = self.env["hr.attendance.offsystem.hub"].with_user(self.captain).create({
            "department_id": self.department.id,
            "month_date": self.month,
        })
        hub.action_export_bm02()
        content = BytesIO(base64.b64decode(hub.export_file))
        sheet = load_workbook(content, data_only=True)["BM02"]
        self.assertEqual(
            sheet.cell(row=10, column=12).value,
            "Ca ngoài app\n2 ảnh minh chứng: evidence-1.jpg, evidence-2.jpg",
        )

    def test_hr_unlink_deletes_linked_attachments(self):
        attachment = self._make_attachment(
            "evidence-1.png", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(attachment_ids=[(6, 0, [attachment.id])])
        )
        attachment_id = attachment.id
        # Start like a real request, with nothing read before.
        self.env.flush_all()
        self.env.invalidate_all()
        # An HR role alone is refused; it takes an Attendance role.
        with self.assertRaises(AccessError):
            close.with_user(self.hr_user).unlink()
        self.assertTrue(attachment.exists())
        close.with_user(self.attendance_manager).unlink()
        self.assertFalse(
            self.env["ir.attachment"].sudo().browse(attachment_id).exists()
        )

    def test_saved_close_cannot_change_evidence_fields(self):
        attachment = self._make_attachment(
            "evidence-1.png", EVIDENCE_ATTACHMENT_DESCRIPTION,
        )
        close = self.env["hr.attendance.offsystem.close"].with_user(self.captain).create(
            self._close_vals(
                evidence_note="Ghi chú ban đầu",
                attachment_ids=[(6, 0, [attachment.id])],
            )
        )
        with self.assertRaises(UserError):
            close.write({"evidence_note": "Đổi ghi chú"})
        with self.assertRaises(UserError):
            close.with_user(self.hr_user).write({
                "attachment_ids": [(5, 0, 0)],
            })
        self.assertEqual(close.evidence_note, "Ghi chú ban đầu")
        self.assertIn(attachment, close.attachment_ids)
