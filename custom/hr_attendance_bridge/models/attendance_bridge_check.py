# -*- coding: utf-8 -*-

from contextlib import contextmanager

from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.misc import Callbacks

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


# A try costs as much as the write, and the agent waits only a few seconds.
MAX_CHECKED_ITEMS = 30


@contextmanager
def _undone(cr):
    """Undo everything done inside, including work queued for after the commit."""
    savepoint = cr.savepoint()
    names = ("postcommit", "prerollback", "postrollback")
    queues = {name: getattr(cr, name) for name in names}
    for name in names:
        setattr(cr, name, Callbacks())
    try:
        yield
    finally:
        try:
            savepoint.close(rollback=True)
        finally:
            for name, queue in queues.items():
                setattr(cr, name, queue)


class HrAttendanceBridgeCheck(models.AbstractModel):
    """Tell the agent whether Odoo would refuse a change, before it makes a card.

    Each change is really written and then undone, so the answer is the one the
    write would give. The rules below only name the common refusals.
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
        if "evidence" in payload:
            raise BridgeHttpError(
                400, "invalid_input", "evidence is not checked here; send it with the proposal."
            )
        raw_items = args.get("items")
        batch = (
            [item for item in raw_items if isinstance(item, dict)]
            if isinstance(raw_items, list)
            else []
        ) or [args]
        if len(batch) > MAX_CHECKED_ITEMS:
            message = f"Chưa kiểm tra: mỗi lần chỉ kiểm tra được tối đa {MAX_CHECKED_ITEMS} mục."
            items = [self._check_result(item, "not_checked", message) for item in batch]
        else:
            # The refusals come from the same methods as in the web client.
            bridge = self.with_context(lang=self.env.user.lang, tz="Asia/Ho_Chi_Minh")
            items = bridge._check_items(action_type, batch)
        return {
            "action_type": action_type,
            "ok": all(item["ok"] for item in items),
            "items": items,
        }

    @api.model
    def _check_result(self, args, code="", message="", extra=None, reason_required=False):
        return {
            **(extra or {}),
            "name": str(args.get("name") or "").strip(),
            "emp_code": str(args.get("emp_code") or "").strip(),
            "ok": not code,
            "code": code,
            "message": message,
            "hr_can_do": code in HR_CAN_DO,
            "reason_required": reason_required,
        }

    @api.model
    def _check_items(self, action_type, batch):
        """All items are prepared first, then written in order, as a real batch is."""
        prepared = [
            self._refusal_of(self._prepare_check, action_type, item) for item in batch
        ]
        results = []
        with _undone(self.env.cr):
            for item, (write, code, message, extra) in zip(batch, prepared):
                reason_required = False
                if not code:
                    attendance, stored, reason_required = write
                    _none, code, message, extra = self._refusal_of(
                        self._try_write, action_type, item, stored, attendance
                    )
                results.append(
                    self._check_result(
                        item, code, message, extra, reason_required and not code
                    )
                )
        return results

    @api.model
    def _refusal_of(self, step, *args):
        """(result, code, message, extra) of a step that raises or returns a refusal."""
        try:
            with self.env.cr.savepoint():
                result, code, message = step(*args)
                self.env.flush_all()
            return result, code, message, {}
        except BridgeHttpError as exc:
            return None, exc.code, exc.message, exc.extra
        except AccessError as exc:
            return None, "forbidden", str(exc), {}
        except (UserError, ValueError, TypeError, KeyError) as exc:
            return None, "invalid_input", str(exc), {}

    @api.model
    def _prepare_check(self, action_type, args):
        # The agent checks before it asks the user for a reason.
        filled = {
            **args,
            "reason": args.get("reason") or "-",
            "note": args.get("note") or "-",
        }
        names_someone = args.get("emp_code") or args.get("name")
        if names_someone and not self._employees(self.env, args):
            return (
                None,
                "employee_not_found",
                "Không tìm thấy nhân viên trong phạm vi bạn được xem.",
            )
        if action_type in SESSION_ACTIONS:
            code, message = self._shift_refusal(action_type, filled)
            if code:
                return None, code, message
        attendance, stored, _reason = self._prepare_stored_write(action_type, filled, "-")
        # The only difference between the two is the reason or note.
        reason_required = bool(
            self._refusal_of(self._prepare_as_given, action_type, args)[1]
        )
        return (attendance, stored, reason_required), "", ""

    @api.model
    def _prepare_as_given(self, action_type, args):
        self._prepare_stored_write(action_type, args, "-")
        return None, "", ""

    @api.model
    def _try_write(self, action_type, args, stored, attendance):
        if action_type == "attendance.offsystem_close":
            code, message = self._offsystem_refusal(stored)
            if code:
                return None, code, message
        # Present once the overtime protection is installed (attendance_bridge_overtime).
        guarded_write = getattr(self, "_guarded_write", None)
        if not guarded_write:
            self._apply_stored_write(action_type, stored, attendance)
            return None, "", ""
        try:
            with self.env.cr.savepoint():
                guarded_write(action_type, stored, attendance)
        except UserError as exc:
            changes = getattr(exc, "changes", None)
            if changes is None:
                raise
            if args.get("allow_lower_overtime") is not True or any(
                change.get("hidden_overtime_loss") for change in changes
            ):
                return None, "overtime_would_decrease", str(exc)
            self._apply_stored_write(action_type, stored, attendance)
        return None, "", ""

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
