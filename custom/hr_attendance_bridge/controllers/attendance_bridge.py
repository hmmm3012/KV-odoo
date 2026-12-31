# -*- coding: utf-8 -*-

import json
import re

from odoo import http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    MAX_PROPOSAL_BODY_BYTES,
    MAX_USER_LOOKUP_BODY_BYTES,
    USER_LOOKUP_SCOPE,
    BridgeHttpError,
)


class AttendanceBridgeController(http.Controller):
    def _json(self, payload, status=200):
        return request.make_json_response(payload, status=status)

    def _run(self, handler):
        try:
            return handler()
        except BridgeHttpError as exc:
            return self._json(
                {**exc.extra, "error": exc.code, "message": exc.message},
                status=exc.status,
            )
        except AccessError as exc:
            return self._json(
                {"error": "forbidden", "message": str(exc)}, status=403
            )
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            return self._json(
                {"error": "invalid_input", "message": str(exc)}, status=400
            )

    def _bearer(self):
        header = request.httprequest.headers.get("Authorization") or ""
        match = re.match(r"^Bearer\s+(\S+)$", header.strip(), re.I)
        return match.group(1) if match else None

    def _auth_platform(self, scope):
        if not request.env["hr.attendance.bridge"]._verify_platform_token(
            self._bearer(), scope
        ):
            raise BridgeHttpError(
                401, "unauthenticated", "Platform token is missing or invalid."
            )

    def _auth(self):
        env = request.env
        claims = env["hr.attendance.bridge"].verify_token(self._bearer())
        if not claims:
            raise BridgeHttpError(
                401, "unauthenticated", "Delegation token is missing or invalid."
            )
        user = env["res.users"].sudo().browse(claims["odoo_uid"]).exists()
        if not user or not user.active:
            raise BridgeHttpError(
                401, "unauthenticated", "Delegation token user is invalid."
            )
        # A captain's record rules are cheap to run but have a huge planner cost,
        # so PostgreSQL spends about 5 s compiling the query. For this request only.
        env.cr.execute("SET LOCAL jit = off")
        return env(user=claims["odoo_uid"])

    def _body(self, max_bytes=None):
        if max_bytes is not None:
            declared = request.httprequest.content_length
            if declared is not None and declared > max_bytes:
                raise BridgeHttpError(
                    413,
                    "payload_too_large",
                    f"Request body is too large (max {max_bytes} bytes).",
                )
        raw = request.httprequest.get_data(as_text=True)
        if max_bytes is not None and len(raw.encode("utf-8")) > max_bytes:
            raise BridgeHttpError(
                413,
                "payload_too_large",
                f"Request body is too large (max {max_bytes} bytes).",
            )
        if not raw:
            return {}
        try:
            payload = json.loads(raw)
        except Exception:
            raise BridgeHttpError(
                400, "invalid_input", "Body must be a JSON object."
            ) from None
        if not isinstance(payload, dict):
            raise BridgeHttpError(
                400, "invalid_input", "Body must be a JSON object."
            )
        return payload

    @http.route(
        "/whoami",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def whoami(self, **kwargs):
        def work():
            env = self._auth()
            return self._json(env["hr.attendance.bridge"].whoami_profile())

        return self._run(work)

    # POST keeps the searched name or email out of access logs.
    @http.route(
        "/platform/users/lookup",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def platform_users_lookup(self, **kwargs):
        def work():
            self._auth_platform(USER_LOOKUP_SCOPE)
            body = self._body(max_bytes=MAX_USER_LOOKUP_BODY_BYTES)
            return self._json(
                request.env["hr.attendance.bridge"]._lookup_platform_users(body)
            )

        return self._run(work)

    @http.route(
        "/attendance/shifts",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def shifts(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_shifts(args))

        return self._run(work)

    @http.route(
        "/attendance/yard-queue",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def yard_queue(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_yard_queue(args))

        return self._run(work)

    @http.route(
        "/attendance/units",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def units(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_units(args))

        return self._run(work)

    @http.route(
        "/attendance/shift-detail",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def shift_detail(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_shift_detail(args))

        return self._run(work)

    @http.route(
        "/attendance/timesheet",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def timesheet(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_timesheet(args))

        return self._run(work)

    @http.route(
        "/attendance/timesheet-export",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def timesheet_export(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].export_timesheet(args))

        return self._run(work)

    @http.route(
        "/attendance/offsystem-closes",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def offsystem_closes(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(
                env["hr.attendance.bridge"].lookup_offsystem_closes(args)
            )

        return self._run(work)

    @http.route(
        "/attendance/allowances",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def allowances(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_allowances(args))

        return self._run(work)

    @http.route(
        "/employees",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def employees(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_employees(args))

        return self._run(work)

    @http.route(
        "/kpi/sheet",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def kpi_sheet(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_kpi_sheet(args))

        return self._run(work)

    @http.route(
        "/contracts",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def contracts(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_contracts(args))

        return self._run(work)

    @http.route(
        "/attendance/proposals",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def create_proposal(self, **kwargs):
        def work():
            env = self._auth()
            body = self._body(max_bytes=MAX_PROPOSAL_BODY_BYTES)
            return self._json(env["hr.attendance.bridge"].create_proposal(body))

        return self._run(work)

    @http.route(
        "/attendance/proposals/preview",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def preview_proposal(self, **kwargs):
        def work():
            env = self._auth()
            body = self._body()
            return self._json(env["hr.attendance.bridge"].preview_proposal(body))

        return self._run(work)

    @http.route(
        "/attendance/proposals/<string:proposal_id>/claim",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def claim_proposal(self, proposal_id, **kwargs):
        def work():
            env = self._auth()
            body = self._body()
            return self._json(
                env["hr.attendance.bridge"].claim_proposal(proposal_id, body)
            )

        return self._run(work)

    @http.route(
        "/attendance/proposals/<string:proposal_id>/execute",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def execute_proposal(self, proposal_id, **kwargs):
        def work():
            env = self._auth()
            body = self._body()
            return self._json(
                env["hr.attendance.bridge"].execute_proposal(proposal_id, body)
            )

        return self._run(work)

    @http.route(
        "/attendance/proposals/<string:proposal_id>/dismiss",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def dismiss_proposal(self, proposal_id, **kwargs):
        def work():
            env = self._auth()
            body = self._body()
            return self._json(
                env["hr.attendance.bridge"].dismiss_proposal(proposal_id, body)
            )

        return self._run(work)
