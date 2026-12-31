# -*- coding: utf-8 -*-
"""Overtime figures, preview and guard for writes that come from the bot.

The preview runs the real write and rolls it back, so the figures it shows are the
ones the write would leave. Editing by hand in Odoo does not pass through here.
"""

from contextlib import contextmanager

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare
from odoo.tools.misc import Callbacks

from .attendance_bridge import (
    ALLOW_LOWER,
    GUARDED_ACTIONS,
    OVERTIME_ERROR,
    SESSION_ACTIONS,
    WRITE_ERRORS,
    BridgeHttpError,
    OvertimeDecreaseError,
)


# A rehearsal costs as much as the write, about 0.1 s for each shift, and the agent
# waits 5 s for an answer.
MAX_REHEARSED_ITEMS = 30

# These decide the overtime of one shift. They do not split the day again.
OVERTIME_DECISIONS = {"attendance.captain_overtime", "attendance.hr_overtime"}
# These split the day again and also approve the pending overtime of every shift that day.
TIME_CORRECTIONS = {"attendance.confirm_checkout", "attendance.correct_boundary"}


def _overtime(totals):
    return totals["overtime_pending_hours"] + totals["overtime_approved_hours"]


def _overtime_loss(before, after):
    """Hours of overtime lost. Approved overtime turned back into pending counts too."""
    loss = max(
        _overtime(before) - _overtime(after),
        before["overtime_approved_hours"] - after["overtime_approved_hours"],
    )
    return round(loss, 4) if float_compare(loss, 0.0, precision_digits=4) > 0 else 0.0


def _number(value):
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


@contextmanager
def _rolled_back(cr):
    """Undo everything done inside, including callbacks queued for the end of the transaction."""
    # Runs what was queued before, so only the work done inside is thrown away.
    savepoint = cr.savepoint()
    names = ("postcommit", "prerollback", "postrollback")
    queues = {name: getattr(cr, name) for name in names}
    for name in names:
        setattr(cr, name, Callbacks())
    try:
        yield
    finally:
        try:
            # Clears the record caches and the precommit queue as well.
            savepoint.close(rollback=True)
        finally:
            for name, queue in queues.items():
                setattr(cr, name, queue)


class HrAttendanceBridge(models.AbstractModel):
    _inherit = "hr.attendance.bridge"

    # -- figures --------------------------------------------------------
    @api.model
    def _hour_totals(self, attendance):
        """Regular hours, overtime with its state, and their sum, for one shift."""
        shift = attendance.sudo()
        case = shift.overtime_case_ids[:1]
        state = shift.overtime_state
        regular = shift.payroll_regular_hours or 0.0
        pending = approved = 0.0
        if shift.session_state == "denied":
            regular = 0.0
        elif state == "pending_captain":
            pending = shift.overtime_candidate_hours or 0.0
        elif state in ("pending_hr_review", "hr_discrepancy"):
            # Not paid, but HR can still approve up to what the captain accepted.
            pending = case.captain_hours or 0.0
        elif state in ("captain_reviewed", "closed"):
            approved = shift.payroll_overtime_hours or 0.0
        status = "approved" if approved else "pending" if pending else "none"
        return {
            "regular_hours": regular,
            "overtime_pending_hours": pending,
            "overtime_approved_hours": approved,
            "overtime_status": status,
            "total_hours": round(regular + pending + approved, 4),
        }

    @api.model
    def _serialize_attendance(self, env, attendance):
        row = super()._serialize_attendance(env, attendance)
        row["hour_totals"] = self._hour_totals(attendance)
        return row

    # -- the write, measured --------------------------------------------
    @api.model
    def _shifts_affected(self, action_type, args, attendance):
        """The target and every shift that shares its standard day, before or after."""
        Attendance = self.env["hr.attendance"]
        if attendance:
            shift = attendance.sudo()
            employee = shift.employee_id
            moments = [shift.effective_check_in or shift.check_in]
            if (
                action_type == "attendance.correct_boundary"
                and args.get("correction_type") == "check_in"
            ):
                moments.append(self._parse_datetime(args.get("proposed"), "proposed"))
        else:
            employee = self.env["hr.employee"].browse(int(args.get("employee_id") or 0))
            moments = [self._parse_datetime(args.get("check_in"), "check_in")]
        shifts = attendance or Attendance
        for moment in moments:
            shifts |= Attendance._sessions_on_local_day(employee, Attendance._local_day(moment))
        return shifts.sudo()

    @api.model
    def _is_overtime_decision(self, action_type, args, before):
        """The request itself says what happens to the overtime of its own shift."""
        if action_type == "attendance.deny":
            return True
        if action_type == "attendance.captain_overtime" and args.get("rejected") is True:
            return True
        return (
            action_type in OVERTIME_DECISIONS
            and before["overtime_status"] == "pending"
            and (args.get("hours") or 0.0) > 0
        )

    @api.model
    def _may_lower_overtime_of(self, other, action_type, attendance):
        """Whether this kind of write can lower the overtime of another shift that day.

        Looks at the kind of write and never at the hours asked for. The answer is shown
        to users who may not read the other shift, and trying different hours must not
        tell them how much overtime it has.
        """
        # Off-system closes and denied shifts can only take more of the standard day.
        if not attendance or action_type in OVERTIME_DECISIONS:
            return False
        target = attendance.sudo()
        if target.session_state == "denied":
            return False
        if other.session_state == "closed" or other._session_hours_locked(other):
            return False
        if action_type in TIME_CORRECTIONS:
            return True

        # The standard day is shared out in this order, so earlier shifts do not change.
        def position(shift):
            return (shift.effective_check_in or shift.check_in, shift.id)

        return position(other) > position(target)

    @api.model
    def _new_change(self, action_type, args, attendance):
        """What is known about one write before it runs."""
        if attendance:
            shift = attendance.sudo()
            employee = shift.employee_id
            day = self._attendance_local_day(shift)
        else:
            employee = self.env["hr.employee"].sudo().browse(int(args.get("employee_id") or 0))
            day = self.env["hr.attendance"]._local_day(
                self._parse_datetime(args.get("check_in"), "check_in")
            )
        return {
            "ok": True,
            "error": "",
            "message": "",
            "attendance_id": attendance.id if attendance else None,
            "name": employee.name or "",
            "emp_code": employee.emp_code or "",
            "work_date": fields.Date.to_string(day) if day else "",
            "shift": self._shift_label(attendance.sudo()) if attendance else "",
            "before": self._hour_totals(attendance) if attendance else None,
            "after": None,
            "other_shifts": [],
            "hidden_overtime_loss": False,
            "lowers_overtime": False,
            "needs_allow_lower_overtime": False,
        }

    @api.model
    def _write_and_compare(self, action_type, args, attendance, change, proposal=None):
        """Run the real write and fill ``change`` with the hours before and after.

        Returns the overtime, before the write, of the shifts that need the flag. The
        flag cannot permit a loss the user may not see: ``hidden_overtime_loss`` is set
        when that is possible, whatever the hours asked for.
        """
        shifts = self._shifts_affected(action_type, args, attendance)
        if shifts:
            # Compare with what is stored now. If another user is changing one of these
            # shifts, or did so meanwhile, PostgreSQL refuses here and Odoo runs the
            # request again. NOWAIT: waiting for one row while holding another can
            # deadlock with a captain who saves the same day in Odoo. An overtime decision
            # writes the case before the shift, so the write below must not wait for a
            # case either.
            for query in (
                "SELECT id FROM hr_attendance_overtime_case WHERE attendance_id = ANY(%s)"
                " ORDER BY id FOR UPDATE NOWAIT",
                "SELECT id FROM hr_attendance WHERE id = ANY(%s) ORDER BY id FOR UPDATE NOWAIT",
            ):
                self.env.cr.execute(query, (sorted(shifts.ids),), log_exceptions=False)
        labels = {shift.id: self._shift_label(shift) for shift in shifts}
        before = {shift.id: self._hour_totals(shift) for shift in shifts}
        readable = set(self.env["hr.attendance"].search([("id", "in", shifts.ids)]).ids)
        if any(
            shift.id not in readable
            and _overtime(before[shift.id])
            and self._may_lower_overtime_of(shift, action_type, attendance)
            for shift in shifts
        ):
            change["lowers_overtime"] = change["hidden_overtime_loss"] = True
        self._apply_stored_write(action_type, args, attendance, proposal=proposal)
        self.env.flush_all()
        unasked = {}
        for shift in shifts:
            old, new = before[shift.id], self._hour_totals(shift)
            loss = _overtime_loss(old, new)
            is_target = bool(attendance) and shift.id == attendance.id
            if is_target:
                change["before"], change["after"] = old, new
            elif shift.id not in readable:
                # Decided above, before the write. This is a safety net for a day whose
                # split was not up to date.
                if loss:
                    change["lowers_overtime"] = change["hidden_overtime_loss"] = True
                continue
            elif old != new:
                change["other_shifts"].append({
                    "attendance_id": shift.id,
                    "shift": labels[shift.id],
                    "before": old,
                    "after": new,
                })
            if loss:
                change["lowers_overtime"] = True
                if not is_target or not self._is_overtime_decision(action_type, args, old):
                    unasked[str(shift.id)] = [
                        old["overtime_pending_hours"], old["overtime_approved_hours"],
                    ]
        change["needs_allow_lower_overtime"] = bool(unasked)
        return unasked

    @api.model
    def _overtime_message(self, changes):
        lines = []
        for change in changes:
            losses = []
            pairs = [(change["shift"], change["before"], change["after"])] + [
                (other["shift"], other["before"], other["after"])
                for other in change["other_shifts"]
            ]
            for label, old, new in pairs:
                if old and new and _overtime_loss(old, new):
                    state = "đã duyệt" if old["overtime_status"] == "approved" else "chờ duyệt"
                    losses.append(
                        f"ca {label} đang có {_number(old['regular_hours'])} giờ thường và "
                        f"{_number(_overtime(old))} giờ tăng ca {state} "
                        f"(tổng {_number(old['total_hours'])} giờ), "
                        f"sau thay đổi còn {_number(_overtime(new))} giờ tăng ca"
                    )
            if change["hidden_overtime_loss"]:
                losses.append(
                    "trong ngày còn một ca khác có tăng ca, thuộc bãi bạn không được xem, "
                    "có thể bị ảnh hưởng; cần nhân sự xử lý"
                )
            lines.append(f"{change['name'] or 'Nhân viên'}: {'; '.join(losses)}.")
        message = "Chưa ghi, vì thay đổi này làm giảm tăng ca đã có. " + " ".join(lines)
        if any(change["needs_allow_lower_overtime"] for change in changes):
            message += (
                " Hãy kiểm tra lại số giờ, hoặc sửa trực tiếp trên Odoo "
                "nếu đúng là muốn giảm tăng ca."
            )
        return message

    @api.model
    def _guarded_write(self, action_type, args, attendance, proposal=None):
        """The write after a confirmation. The caller holds a savepoint."""
        if action_type not in GUARDED_ACTIONS or (
            action_type in SESSION_ACTIONS and not attendance
        ):
            return self._apply_stored_write(action_type, args, attendance, proposal=proposal)
        change = self._new_change(action_type, args, attendance)
        unasked = self._write_and_compare(
            action_type, args, attendance, change, proposal=proposal
        )
        # The user agreed to lose the overtime that was there when the card was made.
        seen = args.get("overtime_seen") if args.get(ALLOW_LOWER) is True else None
        if change["hidden_overtime_loss"] or any(
            (seen or {}).get(key) != value for key, value in unasked.items()
        ):
            raise OvertimeDecreaseError(self._overtime_message([change]), [change])

    # -- preview --------------------------------------------------------
    @api.model
    def _rehearse_writes(self, action_type, writes):
        """Changes the writes would make, in order. Everything is rolled back.

        Only shifts of the same person influence each other, so each person is
        rolled back separately. That frees the row locks before the next person.
        """
        by_employee = {}
        for position, (attendance, args, _reason) in enumerate(writes):
            employee_id = (
                attendance.sudo().employee_id.id if attendance else args.get("employee_id")
            )
            by_employee.setdefault(employee_id, []).append(position)
        results = [None] * len(writes)
        for positions in by_employee.values():
            with _rolled_back(self.env.cr):
                for position in positions:
                    attendance, args, _reason = writes[position]
                    change = self._new_change(action_type, args, attendance)
                    unasked = {}
                    try:
                        with self.env.cr.savepoint():
                            unasked = self._write_and_compare(
                                action_type, args, attendance, change
                            )
                    except WRITE_ERRORS as exc:
                        change.update(ok=False, error=self._error_code(exc), message=str(exc))
                    results[position] = (change, unasked)
        return results

    @api.model
    def _check_batch_size(self, writes):
        if len(writes) > MAX_REHEARSED_ITEMS:
            raise BridgeHttpError(
                400,
                "batch_too_large",
                f"Mỗi lần chỉ xem trước được tối đa {MAX_REHEARSED_ITEMS} ca. "
                "Hãy chia thành nhiều lần.",
                {"max_items": MAX_REHEARSED_ITEMS},
            )

    @api.model
    def _allow_lower_flag(self, args):
        value = args.get(ALLOW_LOWER)
        if value is None:
            return False
        if not isinstance(value, bool):
            raise BridgeHttpError(400, "invalid_input", f"{ALLOW_LOWER} must be a boolean.")
        return value

    @api.model
    def _check_overtime_kept(self, action_type, writes):
        """Refuse a proposal that would lower overtime nobody asked to lower.

        This is the early answer. The check that protects the data is in _guarded_write.
        """
        if action_type not in GUARDED_ACTIONS:
            return
        if len(writes) > MAX_REHEARSED_ITEMS and not any(
            args.get(ALLOW_LOWER) for _attendance, args, _reason in writes
        ):
            return  # too long to rehearse; unsafe shifts are refused when it is executed
        self._check_batch_size(writes)
        refused = []
        for (_attendance, args, _reason), (change, unasked) in zip(
            writes, self._rehearse_writes(action_type, writes)
        ):
            # Any other problem is reported by the write itself, as before.
            if change["hidden_overtime_loss"] or (unasked and args.get(ALLOW_LOWER) is not True):
                refused.append(change)
            elif unasked:
                args["overtime_seen"] = unasked
        if refused:
            raise BridgeHttpError(
                400, OVERTIME_ERROR, self._overtime_message(refused), {"items": refused}
            )

    @api.model
    def preview_proposal(self, payload):
        """Hours before and after a change, without saving anything."""
        if not isinstance(payload, dict):
            raise BridgeHttpError(400, "invalid_input", "Body must be a JSON object.")
        action_type = self._canonical_action_type(payload.get("action_type"))
        if action_type not in SESSION_ACTIONS:
            raise BridgeHttpError(
                400, "preview_unsupported", "This action_type has no preview."
            )
        args = payload.get("arguments")
        if not isinstance(args, dict):
            raise BridgeHttpError(400, "invalid_input", "arguments must be an object.")
        if isinstance(args.get("items"), list):
            self._check_batch_size(args["items"])
        writes, _is_batch = self._prepare_writes(action_type, args, "")
        changes = [change for change, _unasked in self._rehearse_writes(action_type, writes)]
        return {
            "action_type": action_type,
            "lowers_overtime": any(change["lowers_overtime"] for change in changes),
            "needs_allow_lower_overtime": any(
                change["needs_allow_lower_overtime"] for change in changes
            ),
            "items": changes,
        }
