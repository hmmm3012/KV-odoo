# -*- coding: utf-8 -*-

import logging
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from . import face_detection
from . import face_liveness

_logger = logging.getLogger(__name__)

ADMIN_GROUP = "base.group_system"
REVIEW_LOCK_NAMESPACE = 804457
REVIEW_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
DEFAULT_CHUNK_SIZE = 200
COUNT_FIELDS = (
    "count_live",
    "count_screen_replay",
    "count_print",
    "count_uncertain",
    "count_no_face",
    "count_multiple_faces",
    "count_unreadable",
    "count_no_photo",
    "count_error",
)


class HrAttendanceFaceReviewBatch(models.Model):
    _name = "hr.attendance.face.review.batch"
    _description = "Attendance Face Review Batch"
    _order = "id desc"

    _SCOPE_FIELDS = frozenset({
        "date_from",
        "date_to",
        "company_id",
        "source_filter",
        "result_filter",
        "employee_ids",
        "department_ids",
    })

    name = fields.Char(
        string="Review",
        required=True,
        readonly=True,
        copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code(
            "hr.attendance.face.review"
        ) or "/",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("queued", "Queued"),
            ("running", "Running"),
            ("done", "Done"),
            ("failed", "Failed"),
            ("cancelled", "Cancelled"),
        ],
        string="Status",
        default="draft",
        required=True,
        readonly=True,
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    date_from = fields.Date(
        string="From Date",
        required=True,
        default=lambda self: fields.Date.context_today(self) - timedelta(days=6),
    )
    date_to = fields.Date(
        string="To Date",
        required=True,
        default=lambda self: fields.Date.context_today(self),
    )
    source_filter = fields.Selection(
        [
            ("all", "All Sources"),
            ("personal_web", "Personal Web"),
            ("kiosk", "Kiosk"),
        ],
        string="Source",
        default="all",
        required=True,
    )
    result_filter = fields.Selection(
        [
            ("all", "All Results"),
            ("accepted", "Accepted (Success + Needs Review)"),
            ("success", "Success"),
            ("needs_review", "Needs Review"),
            ("rejected", "Rejected"),
        ],
        string="Punch Result",
        default="all",
        required=True,
        help="All Results includes rejected punches, so attempted screen replays are audited too.",
    )
    employee_ids = fields.Many2many(
        "hr.employee",
        string="Employees",
        help="Leave empty to include every employee.",
    )
    department_ids = fields.Many2many(
        "hr.department",
        string="Departments",
        help="Leave empty to include every department. Sub-departments are included.",
    )

    total_count = fields.Integer(string="Photos to Review", readonly=True, copy=False)
    processed_count = fields.Integer(string="Processed", readonly=True, copy=False)
    progress_percent = fields.Float(
        string="Progress",
        compute="_compute_progress_percent",
        digits=(5, 2),
    )
    max_event_id = fields.Integer(
        string="Last Event Snapshot",
        readonly=True,
        copy=False,
        help="Events created after the review starts are not included in this batch.",
    )
    last_event_id = fields.Integer(string="Last Processed Event", readonly=True, copy=False)

    count_live = fields.Integer(string="Live", readonly=True, copy=False)
    count_screen_replay = fields.Integer(string="Screen Replay", readonly=True, copy=False)
    count_print = fields.Integer(string="Printed Photo", readonly=True, copy=False)
    count_uncertain = fields.Integer(string="Uncertain", readonly=True, copy=False)
    count_no_face = fields.Integer(string="No Face", readonly=True, copy=False)
    count_multiple_faces = fields.Integer(string="Multiple Faces", readonly=True, copy=False)
    count_unreadable = fields.Integer(string="Unreadable", readonly=True, copy=False)
    count_no_photo = fields.Integer(string="Missing Photo", readonly=True, copy=False)
    count_error = fields.Integer(string="Errors", readonly=True, copy=False)

    detector_name = fields.Char(string="Face Detector", readonly=True, copy=False)
    detector_sha256 = fields.Char(string="Detector SHA256", readonly=True, copy=False)
    detector_score_threshold = fields.Float(
        string="Detector Threshold",
        digits=(5, 4),
        readonly=True,
        copy=False,
    )
    detect_max_side = fields.Integer(string="Detect Max Side", readonly=True, copy=False)
    pad_model_name = fields.Char(string="Liveness Model", readonly=True, copy=False)
    pad_model_sha256 = fields.Char(string="Liveness SHA256", readonly=True, copy=False)
    live_threshold = fields.Float(string="Live Threshold", digits=(5, 4), readonly=True, copy=False)
    screen_threshold = fields.Float(
        string="Screen Threshold",
        digits=(5, 4),
        readonly=True,
        copy=False,
    )
    print_threshold = fields.Float(
        string="Print Threshold",
        digits=(5, 4),
        readonly=True,
        copy=False,
    )

    requested_by = fields.Many2one("res.users", string="Requested By", readonly=True)
    started_at = fields.Datetime(string="Started At", readonly=True)
    finished_at = fields.Datetime(string="Finished At", readonly=True)
    last_error = fields.Text(string="Last Error", readonly=True)
    line_ids = fields.One2many(
        "hr.attendance.face.review.line",
        "batch_id",
        string="Results",
        readonly=True,
    )

    @api.depends("processed_count", "total_count")
    def _compute_progress_percent(self):
        for batch in self:
            if batch.total_count:
                batch.progress_percent = min(
                    100.0,
                    batch.processed_count * 100.0 / batch.total_count,
                )
            else:
                batch.progress_percent = 0.0

    def _check_admin(self):
        if self.env.su or self.env.user.has_group(ADMIN_GROUP):
            return
        raise AccessError(self.env._("Only administrators can run attendance face reviews."))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_admin()
        for vals in vals_list:
            vals.setdefault("requested_by", self.env.uid)
        return super().create(vals_list)

    def write(self, vals):
        self._check_admin()
        if set(vals) & self._SCOPE_FIELDS and any(batch.state != "draft" for batch in self):
            raise UserError(self.env._(
                "A review cannot change its scope after it has started. Create a new review instead."
            ))
        return super().write(vals)

    def unlink(self):
        self._check_admin()
        return super().unlink()

    def _date_bounds_utc(self):
        self.ensure_one()
        start_local = REVIEW_TZ.localize(datetime.combine(self.date_from, time.min))
        end_local = REVIEW_TZ.localize(datetime.combine(self.date_to + timedelta(days=1), time.min))
        return (
            start_local.astimezone(pytz.utc).replace(tzinfo=None),
            end_local.astimezone(pytz.utc).replace(tzinfo=None),
        )

    def _scope_where(self, upper_event_id=None):
        self.ensure_one()
        start, end = self._date_bounds_utc()
        clauses = [
            "e.company_id = %s",
            "e.server_time >= %s",
            "e.server_time < %s",
        ]
        params = [self.company_id.id, start, end]
        if self.source_filter and self.source_filter != "all":
            clauses.append("e.source = %s")
            params.append(self.source_filter)
        if self.result_filter == "accepted":
            clauses.append("e.result IN ('success', 'needs_review')")
        elif self.result_filter and self.result_filter != "all":
            clauses.append("e.result = %s")
            params.append(self.result_filter)
        if self.employee_ids:
            clauses.append("e.employee_id = ANY(%s)")
            params.append(self.employee_ids.ids)
        if self.department_ids:
            department_ids = self.env["hr.department"].sudo().search([
                ("id", "child_of", self.department_ids.ids),
            ]).ids
            if not department_ids:
                clauses.append("1 = 0")
            else:
                clauses.append("e.department_id = ANY(%s)")
                params.append(department_ids)
        if upper_event_id is not None:
            clauses.append("e.id <= %s")
            params.append(int(upper_event_id))
        attachment_exists = """
            EXISTS (
                SELECT 1
                  FROM ir_attachment a
                 WHERE a.res_model = 'hr.attendance.event'
                   AND a.res_field = 'face_image'
                   AND a.res_id = e.id
                   AND (a.store_fname IS NOT NULL OR a.db_datas IS NOT NULL)
            )
        """
        return " AND ".join(clauses + [attachment_exists]), params

    def _scope_stats(self):
        self.ensure_one()
        self.env.flush_all()
        where, params = self._scope_where()
        self.env.cr.execute(
            "SELECT COUNT(*), COALESCE(MAX(e.id), 0) FROM hr_attendance_event e WHERE " + where,
            params,
        )
        count, max_event_id = self.env.cr.fetchone()
        return int(count or 0), int(max_event_id or 0)

    def _next_event_ids(self, limit):
        self.ensure_one()
        self.env.flush_all()
        where, params = self._scope_where(self.max_event_id or 0)
        where += " AND e.id > %s ORDER BY e.id LIMIT %s"
        params = list(params) + [self.last_event_id or 0, int(limit)]
        self.env.cr.execute("SELECT e.id FROM hr_attendance_event e WHERE " + where, params)
        return [row[0] for row in self.env.cr.fetchall()]

    def _chunk_size(self):
        value = self.env["ir.config_parameter"].sudo().get_param(
            "hr_attendance_face_review.chunk_size",
            str(DEFAULT_CHUNK_SIZE),
        )
        try:
            return max(10, min(1000, int(value)))
        except (TypeError, ValueError):
            return DEFAULT_CHUNK_SIZE

    def _in_quiet_hours(self, now=None):
        param = self.env["ir.config_parameter"].sudo()
        start_value = (param.get_param("hr_attendance_face_review.quiet_start", "15:45") or "").strip()
        end_value = (param.get_param("hr_attendance_face_review.quiet_end", "17:15") or "").strip()
        if not start_value or not end_value:
            return False

        def parse_clock(value):
            try:
                hour, minute = value.split(":", 1)
                return time(int(hour), int(minute))
            except (TypeError, ValueError):
                return None

        start = parse_clock(start_value)
        end = parse_clock(end_value)
        if start is None or end is None:
            return False
        if now is None:
            now = datetime.now(REVIEW_TZ).time()
        elif hasattr(now, "time"):
            now = now.time()
        if start <= end:
            return start <= now < end
        return now >= start or now < end

    def _snapshot_model_fields(self):
        return {
            "detector_name": face_detection.YUNET_MODEL,
            "detector_sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
            "detector_score_threshold": face_detection.SCORE_THRESHOLD,
            "detect_max_side": face_detection.DETECT_MAX_SIDE,
            "pad_model_name": face_liveness.PAD_MODEL_NAME,
            "pad_model_sha256": face_liveness.PAD_MODEL_SHA256,
            "live_threshold": face_liveness.PAD_LIVE_THRESHOLD,
            "screen_threshold": face_liveness.PAD_SCREEN_THRESHOLD,
            "print_threshold": face_liveness.PAD_PRINT_THRESHOLD,
        }

    def _notification(self, message, notification_type="success"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Face Review"),
                "message": message,
                "type": notification_type,
                "sticky": False,
            },
        }

    def action_preview_count(self):
        self.ensure_one()
        self._check_admin()
        if self.state != "draft":
            raise UserError(self.env._("Only draft reviews can be counted."))
        count, _max_event_id = self._scope_stats()
        self.write({"total_count": count})
        return self._notification(
            self.env._("%(count)s punch photos match this review.", count=count)
        )

    def action_start(self):
        self.ensure_one()
        self._check_admin()
        if self.state != "draft":
            raise UserError(self.env._("Only draft reviews can be started."))
        if self.date_from > self.date_to:
            raise UserError(self.env._("The from date must be before the to date."))
        active = self.search([
            ("state", "in", ("queued", "running")),
            ("id", "!=", self.id),
        ], limit=1)
        if active:
            raise UserError(self.env._(
                "Another face review is already queued or running. Wait for it to finish."
            ))
        if not face_detection._get_yunet_detector():
            raise UserError(self.env._("The YuNet face detector is unavailable."))
        if not face_liveness.model_available():
            raise UserError(self.env._("The MiniFASNet anti-spoofing model is unavailable."))
        count, max_event_id = self._scope_stats()
        if not count:
            raise UserError(self.env._("No punch photo matches this review."))
        values = {
            "state": "queued",
            "total_count": count,
            "processed_count": 0,
            "max_event_id": max_event_id,
            "last_event_id": 0,
            "requested_by": self.env.uid,
            "started_at": False,
            "finished_at": False,
            "last_error": False,
        }
        values.update({field: 0 for field in COUNT_FIELDS})
        values.update(self._snapshot_model_fields())
        self.write(values)
        return self._notification(
            self.env._(
                "%(count)s photos queued. Processing will run in the background.",
                count=count,
            )
        )

    def action_cancel(self):
        self.ensure_one()
        self._check_admin()
        if self.state not in ("queued", "running"):
            raise UserError(self.env._("Only a queued or running review can be cancelled."))
        self.write({"state": "cancelled", "finished_at": fields.Datetime.now()})
        return self._notification(self.env._("The review was cancelled."), "warning")

    def action_retry(self):
        self.ensure_one()
        self._check_admin()
        if self.state not in ("failed", "cancelled"):
            raise UserError(self.env._("Only a failed or cancelled review can be retried."))
        active = self.search([
            ("state", "in", ("queued", "running")),
            ("id", "!=", self.id),
        ], limit=1)
        if active:
            raise UserError(self.env._(
                "Another face review is already queued or running. Wait for it to finish."
            ))
        self.write({
            "state": "queued",
            "finished_at": False,
            "last_error": False,
        })
        return self._notification(self.env._("The review was queued again."))

    def action_open_lines(self):
        self.ensure_one()
        self._check_admin()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Face Review Results"),
            "res_model": "hr.attendance.face.review.line",
            "view_mode": "list,form",
            "domain": [("batch_id", "=", self.id)],
            "context": {
                "default_batch_id": self.id,
                "create": False,
                "delete": False,
            },
        }

    def _line_values(self, event):
        employee = event.employee_id.sudo()
        department = event.department_id or employee.department_id
        base = {
            "batch_id": self.id,
            "event_id": event.id,
            "employee_id": employee.id or False,
            "employee_name": employee.name or "",
            "employee_code": employee.emp_code or "",
            "department_id": department.id or False,
            "department_name": department.name or "",
            "event_type": event.event_type,
            "source": event.source,
            "event_result": event.result,
            "server_time": event.server_time,
            "live_face_count": event.face_count or 0,
            "checked": False,
            "checked_by": False,
            "checked_at": False,
            "admin_note": False,
        }
        try:
            photo = event.with_context(bin_size=False).face_image
        except FileNotFoundError:
            _logger.warning("Face review photo file is missing for event %s.", event.id)
            base.update({
                "face_outcome": "unreadable",
                "liveness_outcome": False,
                "face_count": 0,
                "boxes": [],
                "duration_ms": 0.0,
                "error_message": "attachment_file_missing",
            })
            return base
        except Exception as exc:
            _logger.warning("Could not read face review photo for event %s: %s", event.id, exc)
            base.update({
                "face_outcome": "error",
                "liveness_outcome": False,
                "face_count": 0,
                "boxes": [],
                "duration_ms": 0.0,
                "error_message": (str(exc) or "attachment_read_error")[:300],
            })
            return base
        if not photo:
            base.update({
                "face_outcome": "no_photo",
                "liveness_outcome": False,
                "face_count": 0,
                "boxes": [],
                "duration_ms": 0.0,
            })
            return base
        try:
            analysis = face_liveness.analyze_photo(photo)
        except Exception as exc:
            _logger.exception("Face review analysis failed for event %s.", event.id)
            base.update({
                "face_outcome": "error",
                "liveness_outcome": False,
                "face_count": 0,
                "boxes": [],
                "duration_ms": 0.0,
                "error_message": (str(exc) or "analysis_error")[:300],
            })
            return base
        base.update({
            "face_outcome": analysis.get("face_outcome") or "error",
            "liveness_outcome": analysis.get("liveness_outcome") or False,
            "face_count": analysis.get("face_count") or 0,
            "max_score": analysis.get("max_score"),
            "boxes": analysis.get("boxes") or [],
            "image_width": analysis.get("image_width") or 0,
            "image_height": analysis.get("image_height") or 0,
            "live_score": analysis.get("live_score"),
            "paper_score": analysis.get("paper_score"),
            "screen_score": analysis.get("screen_score"),
            "duration_ms": analysis.get("duration_ms") or 0.0,
            "error_message": analysis.get("error_message") or False,
        })
        return base

    def _count_values(self, line):
        face_outcome = line.face_outcome
        liveness = line.liveness_outcome
        result = {}
        if liveness == "live":
            result["count_live"] = 1
        elif liveness == "screen_replay_suspected":
            result["count_screen_replay"] = 1
        elif liveness == "print_suspected":
            result["count_print"] = 1
        elif liveness == "uncertain":
            result["count_uncertain"] = 1
        elif face_outcome == "no_face":
            result["count_no_face"] = 1
        elif face_outcome == "multiple_faces":
            result["count_multiple_faces"] = 1
        elif face_outcome == "unreadable":
            result["count_unreadable"] = 1
        elif face_outcome == "no_photo":
            result["count_no_photo"] = 1
        elif face_outcome == "error" or liveness == "error":
            result["count_error"] = 1
        return result

    def _process_chunk(self):
        self.ensure_one()
        if self.state in ("done", "failed", "cancelled"):
            return
        if self.state == "queued":
            self.write({"state": "running", "started_at": fields.Datetime.now()})
        ids = self._next_event_ids(self._chunk_size())
        if not ids:
            self.write({"state": "done", "finished_at": fields.Datetime.now()})
            return
        events = self.env["hr.attendance.event"].sudo().browse(ids)
        counts = {field: self[field] for field in COUNT_FIELDS}
        line_model = self.env["hr.attendance.face.review.line"].sudo()
        existing_event_ids = set(line_model.search([
            ("batch_id", "=", self.id),
            ("event_id", "in", ids),
        ]).mapped("event_id").ids)
        for event in events:
            if event.id in existing_event_ids:
                continue
            values = self._line_values(event)
            line = line_model.create(values)
            for field, increment in self._count_values(line).items():
                counts[field] += increment
        values = {
            "last_event_id": max(ids),
            "processed_count": line_model.search_count([("batch_id", "=", self.id)]),
        }
        values.update(counts)
        if len(ids) < self._chunk_size():
            values.update({"state": "done", "finished_at": fields.Datetime.now()})
        self.write(values)

    @api.model
    def _cron_process_batches(self):
        if self._in_quiet_hours():
            return True
        self.env.cr.execute(
            "SELECT pg_try_advisory_xact_lock(%s, %s)",
            [REVIEW_LOCK_NAMESPACE, 0],
        )
        if not self.env.cr.fetchone()[0]:
            return True
        batch = self.search([("state", "in", ("queued", "running"))], order="id", limit=1)
        if not batch:
            return True
        try:
            with self.env.cr.savepoint():
                batch._process_chunk()
        except Exception as exc:
            _logger.exception("Face review batch %s failed.", batch.id)
            batch.write({
                "state": "failed",
                "last_error": (str(exc) or "review_failed")[:1000],
                "finished_at": fields.Datetime.now(),
            })
        return True


class HrAttendanceFaceReviewLine(models.Model):
    _name = "hr.attendance.face.review.line"
    _description = "Attendance Face Review Line"
    _order = "server_time desc, id desc"

    batch_id = fields.Many2one(
        "hr.attendance.face.review.batch",
        string="Review",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="batch_id.company_id",
        store=True,
        readonly=True,
        index=True,
    )
    event_id = fields.Many2one(
        "hr.attendance.event",
        string="Attendance Event",
        ondelete="set null",
        index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee",
        string="Employee",
        ondelete="set null",
        index=True,
        readonly=True,
    )
    employee_name = fields.Char(string="Employee Name", readonly=True)
    employee_code = fields.Char(string="Employee Code", readonly=True)
    department_id = fields.Many2one(
        "hr.department",
        string="Department",
        ondelete="set null",
        readonly=True,
    )
    department_name = fields.Char(string="Department Name", readonly=True)
    event_type = fields.Selection(
        [("check_in", "Check In"), ("check_out", "Check Out")],
        string="Punch Type",
        readonly=True,
    )
    source = fields.Selection(
        [("personal_web", "Personal Web"), ("kiosk", "Kiosk")],
        string="Source",
        readonly=True,
    )
    event_result = fields.Selection(
        [("success", "Success"), ("rejected", "Rejected"), ("needs_review", "Needs Review")],
        string="Punch Result",
        readonly=True,
    )
    server_time = fields.Datetime(string="Time", readonly=True, index=True)
    live_face_count = fields.Integer(string="Live Pipeline Faces", readonly=True)

    face_outcome = fields.Selection(
        [
            ("single_face", "Single Face"),
            ("no_face", "No Face"),
            ("multiple_faces", "Multiple Faces"),
            ("unreadable", "Unreadable Image"),
            ("no_photo", "Missing Photo"),
            ("error", "Error"),
        ],
        string="Face Result",
        readonly=True,
        index=True,
    )
    liveness_outcome = fields.Selection(
        [
            ("live", "Live"),
            ("screen_replay_suspected", "Screen Replay Suspected"),
            ("print_suspected", "Printed Photo Suspected"),
            ("uncertain", "Uncertain"),
            ("error", "Liveness Error"),
        ],
        string="Liveness Result",
        readonly=True,
        index=True,
    )
    face_count = fields.Integer(string="Faces Detected", readonly=True)
    max_score = fields.Float(string="Max Detector Score", digits=(16, 6), readonly=True)
    live_score = fields.Float(string="Live Score", digits=(16, 6), readonly=True)
    paper_score = fields.Float(string="Paper Score", digits=(16, 6), readonly=True)
    screen_score = fields.Float(string="Screen Score", digits=(16, 6), readonly=True)
    boxes = fields.Json(string="Face Boxes", readonly=True, default=list)
    image_width = fields.Integer(string="Image Width", readonly=True)
    image_height = fields.Integer(string="Image Height", readonly=True)
    duration_ms = fields.Float(string="Processing Time (ms)", digits=(16, 3), readonly=True)
    error_message = fields.Text(string="Error", readonly=True)
    photo = fields.Binary(
        string="Punch Photo",
        compute="_compute_photo",
        readonly=True,
    )
    checked = fields.Boolean(string="Checked", default=False)
    checked_by = fields.Many2one("res.users", string="Checked By", readonly=True)
    checked_at = fields.Datetime(string="Checked At", readonly=True)
    admin_note = fields.Text(string="Admin Note")

    _batch_event_uniq = models.Constraint(
        "unique(batch_id, event_id)",
        "Each attendance event can appear only once in a review batch.",
    )

    @api.depends("event_id")
    def _compute_photo(self):
        for line in self:
            event = line.sudo().event_id
            if not event:
                line.photo = False
                continue
            try:
                line.photo = event.with_context(bin_size=False).face_image
            except Exception:
                # A missing filestore object must not break the review form.
                line.photo = False

    def _check_admin(self):
        if self.env.su or self.env.user.has_group(ADMIN_GROUP):
            return
        raise AccessError(self.env._("Only administrators can review attendance photos."))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_admin()
        return super().create(vals_list)

    def write(self, vals):
        self._check_admin()
        return super().write(vals)

    def action_mark_checked(self):
        self._check_admin()
        self.write({
            "checked": True,
            "checked_by": self.env.uid,
            "checked_at": fields.Datetime.now(),
        })
        return True

    def action_open_event(self):
        self.ensure_one()
        self._check_admin()
        if not self.event_id:
            raise UserError(self.env._("The attendance event no longer exists."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Attendance Event"),
            "res_model": "hr.attendance.event",
            "view_mode": "form",
            "res_id": self.event_id.id,
            "target": "current",
        }
