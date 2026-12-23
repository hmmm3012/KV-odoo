# -*- coding: utf-8 -*-

import base64
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import BridgeHttpError
from odoo.addons.hr_attendance_offsystem.models.offsystem_close import (
    EVIDENCE_ATTACHMENT_DESCRIPTION,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"png-evidence-payload"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"jpeg-evidence-payload"
WEBP_BYTES = (
    b"RIFF"
    + (20).to_bytes(4, "little")
    + b"WEBP"
    + b"VP8 "
    + b"webp-evidence-payload"
)


@tagged("post_install", "-at_install")
class TestOffsystemEvidenceBridge(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.attendance_standard_hours = 8.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.location = cls.env["hr.attendance.location"].create({
            "name": "Evidence Lot",
            "latitude": 10.8231,
            "longitude": 106.6297,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.other_location = cls.env["hr.attendance.location"].create({
            "name": "Other Evidence Lot",
            "latitude": 10.83,
            "longitude": 106.63,
            "allowed_radius_meters": 250,
            "max_gps_accuracy_meters": 80,
            "company_id": cls.company.id,
        })
        cls.yard = cls.env["hr.department"].create({
            "name": "Evidence Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.location.id,
        })
        cls.other_yard = cls.env["hr.department"].create({
            "name": "Other Evidence Yard",
            "company_id": cls.company.id,
            "attendance_location_id": cls.other_location.id,
        })
        cls.employee = cls.env["hr.employee"].create({
            "name": "Evidence Employee",
            "emp_code": "KV-EVID-001",
            "company_id": cls.company.id,
            "department_id": cls.yard.id,
        })
        cls.captain = new_test_user(
            cls.env,
            login="evidence_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.yard
        cls.same_yard_captain = new_test_user(
            cls.env,
            login="evidence_same_yard_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.same_yard_captain.hr_authorized_department_ids = cls.yard
        cls.other_captain = new_test_user(
            cls.env,
            login="evidence_other_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.other_captain.hr_authorized_department_ids = cls.other_yard
        cls.hr_officer = new_test_user(
            cls.env,
            login="evidence_hr_officer",
            groups=(
                "hr.group_hr_user,"
                "hr_attendance.group_hr_attendance_officer"
            ),
        )
        cls.hr_manager = new_test_user(
            cls.env,
            login="evidence_hr_manager",
            groups="hr.group_hr_user,hr_attendance.group_hr_attendance_manager",
        )
        cls.hr_only = new_test_user(
            cls.env, login="evidence_hr_only", groups="hr.group_hr_user"
        )
        cls.work_day = fields.Date.today() - timedelta(days=2)

    def _bridge(self, user=None):
        return self.env["hr.attendance.bridge"].with_user(user or self.captain)

    def _evidence_item(self, mime="image/png", raw=None, file_name="photo.png"):
        if raw is None:
            raw = {
                "image/jpeg": JPEG_BYTES,
                "image/png": PNG_BYTES,
                "image/webp": WEBP_BYTES,
            }.get(mime, PNG_BYTES)
        return {
            "file_name": file_name,
            "mime_type": mime,
            "content_base64": base64.b64encode(raw).decode("ascii"),
        }

    def _payload(self, evidence=None, arguments=None, **overrides):
        args = {
            "emp_code": self.employee.emp_code,
            "name": self.employee.name,
            "yard": self.yard.name,
            "reason": "Quên chấm công ca làm việc",
            "check_in": f"{self.work_day} 08:00:00",
            "check_out": f"{self.work_day} 17:00:00",
            "evidence_note": "Ảnh chụp bàn giao ca",
        }
        if arguments:
            args.update(arguments)
        payload = {
            "action_type": "attendance.offsystem_close",
            "arguments": args,
            "summary": "Chốt công ngoài cho Evidence Employee",
        }
        if evidence is not None:
            payload["evidence"] = evidence
        payload.update(overrides)
        return payload

    def _proposal_count(self):
        return self.env["hr.attendance.bridge.proposal"].sudo().search_count([])

    def _proposal_attachment_count(self):
        return self.env["ir.attachment"].sudo().search_count([
            ("res_model", "=", "hr.attendance.bridge.proposal"),
        ])

    def _create_proposal(self, evidence, **kwargs):
        bridge = self._bridge()
        result = bridge.create_proposal(self._payload(evidence=evidence, **kwargs))
        proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(result["id"])
        )
        return bridge, result, proposal

    def _proposal_attachments(self, proposal):
        return self.env["ir.attachment"].sudo().search([
            ("res_model", "=", proposal._name),
            ("res_id", "=", proposal.id),
        ], order="id")

    def _claim_and_execute(self, bridge, proposal):
        key = f"evidence-key-{proposal.id}"
        claimed = bridge.claim_proposal(proposal.id, {"idempotency_key": key})
        self.assertEqual(claimed["status"], "processing")
        before = set(self.env["hr.attendance.offsystem.close"].sudo().search([]).ids)
        executed = bridge.execute_proposal(proposal.id, {"idempotency_key": key})
        self.assertEqual(executed["status"], "confirmed")
        after = self.env["hr.attendance.offsystem.close"].sudo().search([])
        created = after.filtered(lambda close: close.id not in before)
        self.assertEqual(len(created), 1)
        return created

    def test_proposal_with_evidence_creates_attachments_and_metadata_only(self):
        evidence = [
            self._evidence_item("image/png", PNG_BYTES, "first.png"),
            self._evidence_item("image/webp", WEBP_BYTES, "second.webp"),
        ]
        _bridge, result, proposal = self._create_proposal(
            evidence,
            arguments={"evidence_note": "Ảnh chụp ca tối"},
        )
        self.assertEqual(result["evidence_count"], 2)
        attachments = self._proposal_attachments(proposal)
        self.assertEqual(len(attachments), 2)
        self.assertEqual(
            attachments.mapped("name"),
            ["evidence-1.png", "evidence-2.webp"],
        )
        self.assertEqual(
            attachments.mapped("mimetype"),
            ["image/png", "image/webp"],
        )
        self.assertTrue(all(not attachment.public for attachment in attachments))
        self.assertEqual(
            sorted(attachments.mapped("description")),
            [EVIDENCE_ATTACHMENT_DESCRIPTION] * 2,
        )
        self.assertEqual(base64.b64decode(attachments[0].datas), PNG_BYTES)
        self.assertEqual(base64.b64decode(attachments[1].datas), WEBP_BYTES)
        stored = json.loads(proposal.arguments_json)
        self.assertEqual(stored["evidence_note"], "Ảnh chụp ca tối")
        self.assertEqual(stored["evidence_count"], 2)
        self.assertNotIn("evidence", stored)
        self.assertNotIn("content_base64", proposal.arguments_json)
        for raw in (PNG_BYTES, WEBP_BYTES):
            encoded = base64.b64encode(raw).decode("ascii")
            self.assertNotIn(encoded, proposal.arguments_json)
            self.assertNotIn(encoded, proposal.reason or "")
            self.assertNotIn(encoded, proposal.summary_vi or "")

    def test_execute_moves_evidence_attachments_to_close(self):
        evidence = [
            self._evidence_item("image/png", PNG_BYTES, "first.png"),
            self._evidence_item("image/jpeg", JPEG_BYTES, "second.jpg"),
        ]
        bridge, _result, proposal = self._create_proposal(evidence)
        attachments = self._proposal_attachments(proposal)
        close = self._claim_and_execute(bridge, proposal)
        attachments.invalidate_recordset()
        self.assertEqual(proposal.state, "confirmed")
        self.assertEqual(close.evidence_note, "Ảnh chụp bàn giao ca")
        self.assertEqual(attachments.mapped("res_model"), [close._name] * 2)
        self.assertEqual(attachments.mapped("res_id"), [close.id] * 2)
        self.assertEqual(set(close.attachment_ids.ids), set(attachments.ids))
        self.assertEqual(base64.b64decode(attachments[0].datas), PNG_BYTES)
        lookup = bridge.lookup_offsystem_closes({
            "date": fields.Date.to_string(self.work_day),
            "yard": self.yard.name,
            "emp_code": self.employee.emp_code,
        })
        row = next(item for item in lookup["closes"] if item["id"] == str(close.id))
        self.assertEqual(row["evidence_note"], "Ảnh chụp bàn giao ca")
        self.assertEqual(row["attachment_count"], 2)
        self.assertEqual(
            row["attachment_names"],
            ["evidence-1.png", "evidence-2.jpg"],
        )
        dumped = json.dumps(lookup)
        self.assertNotIn("content_base64", dumped)
        self.assertNotIn(base64.b64encode(PNG_BYTES).decode("ascii"), dumped)

    def test_dismiss_deletes_pending_evidence_attachments(self):
        bridge, _result, proposal = self._create_proposal([
            self._evidence_item("image/png", PNG_BYTES, "first.png"),
            self._evidence_item("image/jpeg", JPEG_BYTES, "second.jpg"),
        ])
        attachments = self._proposal_attachments(proposal)
        self.assertEqual(len(attachments), 2)
        dismissed = bridge.dismiss_proposal(proposal.id, {})
        self.assertEqual(dismissed["status"], "dismissed")
        proposal.invalidate_recordset()
        self.assertEqual(proposal.state, "dismissed")
        self.assertFalse(attachments.exists())

    def test_expiry_and_own_expire_delete_pending_evidence_attachments(self):
        bridge = self._bridge()
        expired_result = bridge.create_proposal(self._payload(
            evidence=[self._evidence_item("image/png", PNG_BYTES, "first.png")],
        ))
        expired_proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(expired_result["id"])
        )
        expired_attachments = self._proposal_attachments(expired_proposal)
        expired_proposal.write({
            "expires_at": fields.Datetime.now() - timedelta(minutes=5),
        })
        dismissed_result = bridge.create_proposal(self._payload(
            evidence=[self._evidence_item("image/jpeg", JPEG_BYTES, "second.jpg")],
        ))
        dismissed_proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(dismissed_result["id"])
        )
        dismissed_attachments = self._proposal_attachments(dismissed_proposal)
        bridge.dismiss_proposal(dismissed_proposal.id, {})
        expired_proposal.invalidate_recordset()
        self.assertEqual(expired_proposal.state, "expired")
        self.assertFalse(expired_attachments.exists())
        self.assertFalse(dismissed_attachments.exists())

        direct_result = bridge.create_proposal(self._payload(
            evidence=[self._evidence_item("image/webp", WEBP_BYTES, "third.webp")],
        ))
        direct_proposal_id = int(direct_result["id"])
        direct_proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            direct_proposal_id
        )
        direct_attachments = self._proposal_attachments(direct_proposal)
        direct_proposal.write({
            "expires_at": fields.Datetime.now() - timedelta(minutes=5),
        })
        # Not assertRaises: it rolls the expiry back. The controller answers 409 and commits it.
        error = None
        try:
            bridge.claim_proposal(direct_proposal_id, {"idempotency_key": "expired-key"})
        except BridgeHttpError as exc:
            error = exc
        self.assertTrue(error, "an expired proposal must not be claimed")
        self.assertEqual(error.status, 409)
        self.assertEqual(error.code, "expired")
        direct_proposal.invalidate_recordset()
        self.assertEqual(direct_proposal.state, "expired")
        self.assertFalse(direct_attachments.exists())

    def test_unlink_close_deletes_evidence_attachments(self):
        bridge, _result, proposal = self._create_proposal([
            self._evidence_item("image/png", PNG_BYTES, "first.png"),
        ])
        close = self._claim_and_execute(bridge, proposal)
        attachments = close.attachment_ids
        self.assertEqual(len(attachments), 1)
        with self.assertRaises(AccessError):
            close.with_user(self.captain).unlink()
        with self.assertRaisesRegex(AccessError, "quyền Chấm công"):
            close.with_user(self.hr_only).unlink()
        self.assertTrue(close.exists())
        close.with_user(self.hr_manager).unlink()
        self.assertFalse(attachments.exists())

    def test_cron_cleanup_deletes_old_expired_evidence_only(self):
        bridge, _result, old_proposal = self._create_proposal([
            self._evidence_item("image/png", PNG_BYTES, "old.png"),
        ])
        old_attachments = self._proposal_attachments(old_proposal)
        old_proposal.write({
            "state": "expired",
            "expires_at": fields.Datetime.now() - timedelta(hours=2),
        })
        bridge_young, _result, young_proposal = self._create_proposal([
            self._evidence_item("image/jpeg", JPEG_BYTES, "young.jpg"),
        ])
        young_attachments = self._proposal_attachments(young_proposal)
        young_proposal.write({
            "state": "expired",
            "expires_at": fields.Datetime.now() - timedelta(minutes=1),
        })
        bridge_confirmed, _result, confirmed_proposal = self._create_proposal([
            self._evidence_item("image/webp", WEBP_BYTES, "confirmed.webp"),
        ])
        close = self._claim_and_execute(bridge_confirmed, confirmed_proposal)
        close_attachments = close.attachment_ids
        self.env["hr.attendance.bridge.proposal"].sudo()._cron_cleanup_evidence()
        self.assertFalse(old_attachments.exists())
        self.assertTrue(young_attachments.exists())
        self.assertTrue(close_attachments.exists())
        self.assertEqual(close_attachments.mapped("res_model"), [close._name])

    def test_permissions_and_write_lock_after_execute(self):
        bridge, _result, proposal = self._create_proposal([
            self._evidence_item("image/png", PNG_BYTES, "first.png"),
        ])
        close = self._claim_and_execute(bridge, proposal)
        attachments = close.attachment_ids
        self.assertTrue(close.with_user(self.same_yard_captain).read(["evidence_note"]))
        self.assertTrue(
            attachments.with_user(self.same_yard_captain).read(["name", "datas"])
        )
        self.assertTrue(close.with_user(self.hr_officer).read(["evidence_note"]))
        self.assertTrue(
            attachments.with_user(self.hr_officer).read(["name", "datas"])
        )
        self.assertFalse(
            self.env["hr.attendance.offsystem.close"]
            .with_user(self.other_captain)
            .search([("id", "=", close.id)])
        )
        with self.assertRaises(AccessError):
            close.with_user(self.other_captain).check_access("read")
        with self.assertRaises(AccessError):
            attachments.with_user(self.other_captain).read(["name", "datas"])

        _bridge, _result, pending = self._create_proposal([
            self._evidence_item("image/png", PNG_BYTES, "pending.png"),
        ])
        other_bridge = self._bridge(self.other_captain)
        with self.assertRaises(BridgeHttpError) as claim_error:
            other_bridge.claim_proposal(pending.id, {"idempotency_key": "other"})
        self.assertEqual(claim_error.exception.status, 400)
        with self.assertRaises(BridgeHttpError) as execute_error:
            other_bridge.execute_proposal(pending.id, {"idempotency_key": "other"})
        self.assertEqual(execute_error.exception.status, 400)
        with self.assertRaises(AccessError):
            pending.with_user(self.same_yard_captain).read(["arguments_json"])

        with self.assertRaises(UserError):
            close.write({"evidence_note": "Đổi sau khi tạo"})
        with self.assertRaises(UserError):
            close.with_user(self.hr_officer).write({
                "attachment_ids": [(5, 0, 0)],
            })
        self.assertEqual(close.evidence_note, "Ảnh chụp bàn giao ca")
        self.assertEqual(set(close.attachment_ids.ids), set(attachments.ids))
        self.assertEqual(pending.state, "pending")

    def test_invalid_evidence_is_rejected_without_creating_anything(self):
        bridge = self._bridge()
        valid = self._evidence_item("image/png", PNG_BYTES, "ok.png")
        too_big_raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
        too_big = self._evidence_item("image/png", too_big_raw, "big.png")
        cases = [
            ("zero items", []),
            ("too many items", [valid] * 4),
            ("not a list", valid),
            ("item not object", ["not-an-object"]),
            ("unsupported mime", [self._evidence_item("image/gif", PNG_BYTES, "a.gif")]),
            ("magic mismatch", [self._evidence_item("image/png", JPEG_BYTES, "fake.png")]),
            ("empty bytes", [{
                "file_name": "empty.png",
                "mime_type": "image/png",
                "content_base64": "",
            }]),
            ("invalid base64", [{
                "file_name": "bad.png",
                "mime_type": "image/png",
                "content_base64": "not base64!!",
            }]),
            ("data url prefix", [{
                "file_name": "bad.png",
                "mime_type": "image/png",
                "content_base64": "data:image/png;base64,"
                + base64.b64encode(PNG_BYTES).decode("ascii"),
            }]),
            ("too large", [too_big]),
            ("unsafe file name", [
                self._evidence_item("image/png", PNG_BYTES, "../evil.png"),
            ]),
            ("attachment id field", [{
                **valid,
                "attachment_id": 1,
            }]),
            ("evidence note not string", [valid]),
            ("evidence note too long", [valid]),
        ]
        for label, evidence in cases:
            with self.subTest(case=label):
                arguments = {}
                if label == "evidence note not string":
                    arguments = {"evidence_note": 123}
                elif label == "evidence note too long":
                    arguments = {"evidence_note": "x" * 2001}
                before_proposals = self._proposal_count()
                before_attachments = self._proposal_attachment_count()
                with self.assertRaises(BridgeHttpError) as caught:
                    bridge.create_proposal(
                        self._payload(evidence=evidence, arguments=arguments)
                    )
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.code, "invalid_input")
                self.assertEqual(self._proposal_count(), before_proposals)
                self.assertEqual(
                    self._proposal_attachment_count(), before_attachments
                )

    def test_non_offsystem_action_and_batch_reject_evidence(self):
        bridge = self._bridge()
        before_proposals = self._proposal_count()
        before_attachments = self._proposal_attachment_count()
        with self.assertRaises(BridgeHttpError) as caught:
            bridge.create_proposal({
                "action_type": "attendance.allowance_set",
                "arguments": {
                    "emp_code": self.employee.emp_code,
                    "yard": self.yard.name,
                    "date": fields.Date.to_string(self.work_day),
                    "allowance_type": "fuel",
                },
                "summary": "Phụ cấp",
                "evidence": [self._evidence_item("image/png", PNG_BYTES, "ok.png")],
            })
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("only supported", caught.exception.message)
        self.assertEqual(self._proposal_count(), before_proposals)
        self.assertEqual(self._proposal_attachment_count(), before_attachments)

        with self.assertRaises(BridgeHttpError) as caught:
            bridge.create_proposal(self._payload(
                evidence=[self._evidence_item("image/png", PNG_BYTES, "ok.png")],
                attachment_ids=[123],
            ))
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("attachment IDs", caught.exception.message)
        self.assertEqual(self._proposal_count(), before_proposals)
        self.assertEqual(self._proposal_attachment_count(), before_attachments)

        with self.assertRaises(BridgeHttpError) as caught:
            bridge.create_proposal(self._payload(
                evidence=[self._evidence_item("image/png", PNG_BYTES, "ok.png")],
                arguments={"attachment_ids": [123]},
            ))
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("top-level evidence", caught.exception.message)
        self.assertEqual(self._proposal_count(), before_proposals)
        self.assertEqual(self._proposal_attachment_count(), before_attachments)

        item = {
            "emp_code": self.employee.emp_code,
            "name": self.employee.name,
            "yard": self.yard.name,
            "reason": "Quên chấm công",
            "check_in": f"{self.work_day} 08:00:00",
            "check_out": f"{self.work_day} 17:00:00",
        }
        with self.assertRaises(BridgeHttpError) as caught:
            bridge.create_proposal(self._payload(
                evidence=[self._evidence_item("image/png", PNG_BYTES, "ok.png")],
                arguments={"items": [item, item]},
            ))
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("not a batch", caught.exception.message)
        self.assertEqual(self._proposal_count(), before_proposals)
        self.assertEqual(self._proposal_attachment_count(), before_attachments)

    def test_offsystem_close_without_evidence_still_works(self):
        bridge = self._bridge()
        result = bridge.create_proposal(self._payload(evidence=None))
        self.assertEqual(result["evidence_count"], 0)
        proposal = self.env["hr.attendance.bridge.proposal"].sudo().browse(
            int(result["id"])
        )
        self.assertFalse(self._proposal_attachments(proposal))
        close = self._claim_and_execute(bridge, proposal)
        self.assertFalse(close.attachment_ids)
        self.assertEqual(close.evidence_note, "Ảnh chụp bàn giao ca")
        lookup = bridge.lookup_offsystem_closes({
            "date": fields.Date.to_string(self.work_day),
            "yard": self.yard.name,
            "emp_code": self.employee.emp_code,
        })
        row = next(item for item in lookup["closes"] if item["id"] == str(close.id))
        self.assertEqual(row["evidence_note"], "Ảnh chụp bàn giao ca")
        self.assertEqual(row["attachment_count"], 0)
        self.assertEqual(row["attachment_names"], [])
