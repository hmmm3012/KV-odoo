# -*- coding: utf-8 -*-

from odoo import http
from odoo.http import request

from .attendance_bridge import AttendanceBridgeController


class AttendancePunchRangeController(AttendanceBridgeController):
    @http.route(
        "/attendance/punch-range",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        save_session=False,
    )
    def punch_range(self, **kwargs):
        def work():
            env = self._auth()
            args = request.httprequest.args
            return self._json(env["hr.attendance.bridge"].lookup_punch_range(args))

        return self._run(work)
