# -*- coding: utf-8 -*-

import json
import time
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import HttpCase, new_test_user, tagged

from .test_platform_user_lookup import SECRET, sign
from .test_proposal_writes import ProposalCase


class CorrectionCase(ProposalCase):
    def _args(self, shift, **extra):
        return self._on(
            shift,
            correction_type="check_in",
            proposed=fields.Datetime.to_string(shift.check_in + timedelta(hours=1)) + "Z",
            **extra,
        )

    def _stored(self, user, shift, **changes):
        """A claimed time correction as it sits in the table, without create_proposal."""
        args = {
            "correction_type": "check_in",
            "proposed": fields.Datetime.to_string(shift.check_in + timedelta(hours=1)),
            "reason": "lý do thử",
            "expected_shift": self.env["hr.attendance.bridge"]._shift_bounds(shift),
            **changes,
        }
        return self.env["hr.attendance.bridge.proposal"].create({
            "user_id": user.id,
            "attendance_id": shift.id,
            "action_type": "attendance.correct_boundary",
            "method": "hr.attendance.correction.submit_for",
            "arguments_json": json.dumps({k: v for k, v in args.items() if v is not None}),
            "reason": "lý do thử",
            "summary_vi": "Đề xuất thử",
            "expires_at": fields.Datetime.now() + timedelta(minutes=10),
            "state": "processing",
            "claim_key": "key",
        })

    def _assert_refused(self, user, proposal, shift, status):
        self._refused(self._execute, user, proposal, status=status)
        self.assertEqual(proposal.state, "pending")
        self.assertFalse(shift.correction_ids)
        self.assertFalse(shift.effective_check_in)


@tagged("post_install", "-at_install")
class TestProposalCorrection(CorrectionCase):
    def test_edit_rights(self):
        viewer = new_test_user(self.env, login="proposal_viewer", groups="base.group_user")
        self.employee.user_id = viewer
        shift = self._shift()
        self.assertTrue(shift.with_user(viewer).has_access("read"))
        self._assert_refused(viewer, self._stored(viewer, shift), shift, status=403)

    def test_edit_deadline(self):
        shift = self._shift()
        shift.with_context(attendance_original_punch=True).write({
            "check_in": shift.check_in - timedelta(days=3),
            "check_out": shift.check_out - timedelta(days=3),
        })
        proposal = self._create(self.captain, "attendance.correct_boundary", self._args(shift))
        self._claim(self.captain, proposal)
        self.company.attendance_captain_edit_days = 1
        self._assert_refused(self.captain, proposal, shift, status=400)

    def test_captain_own_shift(self):
        self.employee.user_id = self.captain
        shift = self._shift()
        proposed = shift.check_in + timedelta(hours=1)
        self._write(self.captain, "attendance.correct_boundary", self._args(shift))
        self.assertEqual(shift.effective_check_in, proposed)
        self.assertEqual(shift.correction_ids.requester_id, self.captain)
        self.assertEqual(shift.correction_ids.state, "approved", "no extra HR approval")

    def test_shift_times(self):
        shift = self._shift()
        proposal = self._stored(self.captain, shift, expected_shift=None)
        self._assert_refused(self.captain, proposal, shift, status=400)

    def test_bridge_creates_proposals(self):
        shift = self._shift()
        values = self._stored(self.captain, shift).copy_data()[0]
        Proposal = self.env["hr.attendance.bridge.proposal"].with_user(self.captain)
        with self.assertRaises(AccessError):
            Proposal.create(values)

    def test_bridge_updates_proposals(self):
        shift = self._shift()
        proposal = self._create(self.captain, "attendance.correct_boundary", self._args(shift))
        mine = proposal.with_user(self.captain)
        self.assertEqual(mine.state, "pending")
        with self.assertRaises(AccessError):
            mine.write({"arguments_json": "{}"})


@tagged("post_install", "-at_install")
class TestProposalHttp(CorrectionCase, HttpCase):
    """The round trip the platform makes for web chat and Zalo, with a real token."""

    def setUp(self):
        super().setUp()
        env_patch = patch.dict("os.environ", {"ODOO_AGENT_TOKEN_SECRET": SECRET})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def _post(self, route, body):
        token = sign({
            "sub": "test-http",
            "aud": "odoo-agent",
            "odoo_uid": self.captain.id,
            "exp": int(time.time()) + 60,
        })
        response = self.url_open(
            route,
            data=json.dumps(body),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_create_claim_execute(self):
        shift = self._shift()
        proposed = shift.check_in + timedelta(hours=1)
        created = self._post("/attendance/proposals", {
            "action_type": "attendance.correct_boundary",
            "summary": "Đề xuất thử",
            "arguments": self._args(shift),
        })
        route = f"/attendance/proposals/{created['id']}"
        self._post(f"{route}/claim", {"idempotency_key": "http"})
        done = self._post(f"{route}/execute", {"idempotency_key": "http"})
        self.assertEqual(done["status"], "confirmed")
        self.env.invalidate_all()
        self.assertEqual(shift.effective_check_in, proposed)
