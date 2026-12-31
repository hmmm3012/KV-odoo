# -*- coding: utf-8 -*-

from odoo import http
from odoo.http import request

from .attendance_bridge import AttendanceBridgeController

MAX_CHECK_BODY_BYTES = 256 * 1024


class AttendanceBridgeListsController(AttendanceBridgeController):
    @http.route(
        "/attendance/proposals/check",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def check_proposal(self, **kwargs):
        def work():
            env = self._auth()
            body = self._body(max_bytes=MAX_CHECK_BODY_BYTES)
            return self._json(env["hr.attendance.bridge"].check_proposal(body))

        return self._run(work)

    @http.route(
        "/employees/birthdays",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def birthdays(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_birthdays(args))

        return self._run(work)

    @http.route(
        "/contracts/ending",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def contracts_ending(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_contracts_ending(args))

        return self._run(work)
