# -*- coding: utf-8 -*-

from odoo import api, models
from odoo.exceptions import AccessError, UserError, ValidationError

from odoo.addons.hr_attendance_bridge.models.attendance_bridge import (
    ACTION_METHODS,
    SESSION_ACTIONS,
    BridgeHttpError,
)

# Refusals of the user, not of the change itself: HR may still do it.
HR_CAN_DO = {
    "employee_not_in_yard",
    "hr_only",
    "not_own_denial",
    "other_yard",
    "outside_edit_window",
}


class HrAttendanceBridgeCheck(models.AbstractModel):
    """Tell the agent whether Odoo would refuse a change, before it makes a card.

    Nothing is written and no right is changed: each answer comes from the
    checks the real write runs.
    """

    _inherit = "hr.attendance.bridge"

    @api.model
    def check_proposal(self, payload):
        """The body of create_proposal without summary; reason and note may be left out."""
        action_type = self._canonical_action_type(payload.get("action_type"))
        if action_type not in ACTION_METHODS:
            raise BridgeHttpError(400, "invalid_input", "Unsupported action_type.")
        args = payload.get("arguments")
        if not isinstance(args, dict):
            raise BridgeHttpError(400, "invalid_input", "arguments must be an object.")
        raw_items = args.get("items")
        batch = (
            [item for item in raw_items if isinstance(item, dict)]
            if isinstance(raw_items, list)
            else []
        )
        # The refusals come from the same methods as in the web client.
        bridge = self.with_context(lang=self.env.user.lang, tz="Asia/Ho_Chi_Minh")
        items = [bridge._check_one(action_type, item) for item in batch or [args]]
        return {
            "action_type": action_type,
            "ok": all(item["ok"] for item in items),
            "items": items,
        }

    @api.model
    def _check_one(self, action_type, args):
        extra = {}
        try:
            code, message = self._write_refusal(action_type, args)
        except BridgeHttpError as exc:
            code, message, extra = exc.code, exc.message, exc.extra
        except AccessError as exc:
            code, message = "forbidden", str(exc)
        except (UserError, ValidationError, ValueError, TypeError) as exc:
            code, message = "invalid_input", str(exc)
        return {
            **extra,
            "name": str(args.get("name") or "").strip(),
            "emp_code": str(args.get("emp_code") or "").strip(),
            "ok": not code,
            "code": code,
            "message": message,
            "hr_can_do": code in HR_CAN_DO,
        }

    @api.model
    def _write_refusal(self, action_type, args):
        """(code, message), empty when the write would be accepted."""
        # The agent checks before it asks the user for a reason.
        args = {
            **args,
            "reason": args.get("reason") or "-",
            "note": args.get("note") or "-",
        }
        names_someone = args.get("emp_code") or args.get("name")
        if names_someone and not self._employees(self.env, args):
            return (
                "employee_not_found",
                "Không tìm thấy nhân viên trong phạm vi bạn được xem.",
            )
        if action_type in SESSION_ACTIONS:
            refusal = self._shift_refusal(action_type, args)
            if refusal[0]:
                return refusal
        _attendance, stored, _reason = self._prepare_stored_write(action_type, args, "-")
        if action_type == "attendance.offsystem_close":
            return self._offsystem_refusal(stored)
        return "", ""

    @api.model
    def _shift_refusal(self, action_type, args):
        try:
            attendance = self._resolve_one_attendance(self.env, args)
        except BridgeHttpError as exc:
            if exc.message == "Không tìm thấy ca chấm công.":
                return "shift_not_found", exc.message
            raise
        state = attendance.session_state
        if state == "closed":
            return self._edit_block_details(attendance)
        if action_type in ("attendance.hr_overtime", "attendance.restore"):
            if attendance._session_actor_role() != "hr":
                return "hr_only", "Chỉ nhân sự được làm việc này."
            return "", ""
        if action_type == "attendance.undo_deny" and state != "denied":
            return "not_denied", "Ca này không bị từ chối nên không có gì để hoàn tác."
        # Some actions are allowed on a denied shift, so rights come first here.
        refusal = self._decide_block_details(attendance)
        if refusal[0]:
            return refusal
        if action_type == "attendance.undo_deny" and not attendance.can_undo_deny:
            return (
                "not_own_denial",
                "Chỉ đội trưởng đã từ chối ca này hoặc nhân sự được hoàn tác.",
            )
        if state == "denied" and action_type in (
            "attendance.set_recognized_hours",
            "attendance.captain_overtime",
        ):
            return self._edit_block_details(attendance)
        return "", ""

    @api.model
    def _offsystem_refusal(self, stored):
        # new() keeps the record in memory only.
        close = self.env["hr.attendance.offsystem.close"].new({
            key: stored[key]
            for key in ("employee_id", "department_id", "check_in", "check_out", "reason")
        })
        code, error = close._creation_refusal()
        if not code:
            return "", ""
        message = str(error)
        if code == "employee_not_in_yard":
            message += " Chỉ nhân sự được chốt công cho người thuộc bãi khác."
        return code, message
