# -*- coding: utf-8 -*-

from odoo import api, models, tools


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _kv_vi_lang_active(self):
        return "vi_VN" in dict(self.env["res.lang"].get_installed())

    @api.model
    @tools.ormcache("frozenset(self.env.user._get_group_ids())", "debug")
    def _visible_menu_ids(self, debug=False):
        visible = set(super()._visible_menu_ids(debug=debug))
        user = self.env.user
        if user._is_attendance_hr_menu():
            root = self.env.ref("hr_attendance.menu_hr_attendance_root", raise_if_not_found=False)
            allowed_xmlids = (
                "hr_attendance_portal.menu_site_captain_attendance",
                "hr_attendance_portal.menu_site_captain_session",
                "hr_attendance_portal.menu_hr_cross_site_attendance",
                "hr_attendance_portal.menu_hr_attendance_timesheet",
                "hr_attendance_portal.menu_hr_overtime_approved",
                "hr_attendance_offsystem.menu_hr_offsystem_hub",
                "hr_attendance_portal.menu_hr_attendance_more",
            )
            allowed = set()
            for xmlid in allowed_xmlids:
                menu = self.env.ref(xmlid, raise_if_not_found=False)
                if menu:
                    allowed.add(menu.id)
            if root:
                children = self.sudo().with_context(**{"ir.ui.menu.full_list": True}).search([
                    ("parent_id", "=", root.id),
                ])
                visible -= set(children.ids) - allowed
            return frozenset(visible)
        if not user._is_attendance_captain_only():
            return frozenset(visible)
        xmlids = (
            "hr_attendance.menu_hr_attendance_root",
            "hr_attendance_portal.menu_site_captain_attendance",
            "hr_attendance_portal.menu_site_captain_session",
            "hr_attendance_portal.menu_hr_attendance_timesheet",
            "hr_attendance_portal.menu_hr_overtime_approved",
            "hr_attendance_portal.menu_site_captain_event",
            "hr_attendance_offsystem.menu_hr_offsystem_hub",
            "hr_attendance_portal.menu_hr_attendance_more",
            "hr_attendance_portal.menu_site_captain_exception",
            "hr_attendance_portal.menu_hr_department_off",
            "hr_attendance_portal.menu_hr_department_off_calendar",
            "hr_attendance_portal.menu_hr_department_off_list",
            "hr_attendance_portal.menu_hr_department_off_export",
        )
        allowed = set()
        for xmlid in xmlids:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu:
                allowed.add(menu.id)
        return frozenset(visible & allowed)

    @api.model
    def _sync_attendance_root_menu_sequences(self):
        """Keep off-system close after Đã duyệt when portal reorder bumps bar menus to 10+.

        hr_attendance_offsystem may stay at seq 9 until that module upgrades; then it
        sorts before Lượt hợp lệ (10) on production.
        """
        offsystem = self.env.ref(
            "hr_attendance_offsystem.menu_hr_offsystem_hub",
            raise_if_not_found=False,
        )
        if offsystem and offsystem.sequence != 50:
            offsystem.sequence = 50

    @api.model
    def _sync_valid_attendance_label(self):
        """Keep the Vietnamese label after the English source string changes.

        Module upgrades do not overwrite an existing translation, so the old
        name would stay on screen.
        """
        if not self._kv_vi_lang_active():
            return  # Odoo 19 raises on inactive lang in context
        labels = {
            "hr_attendance_portal.menu_site_captain_attendance": "Lượt hợp lệ",
            "hr_attendance_portal.action_site_captain_attendance": "Lượt hợp lệ",
            "hr_attendance_portal.menu_site_captain_exception": "Cần xác minh",
            "hr_attendance_portal.action_site_captain_exception": "Cần xác minh",
            "hr_attendance_portal.menu_site_captain_session": "Ca cần xử lý",
            "hr_attendance_portal.action_site_captain_session": "Ca cần xử lý",
            "hr_attendance_portal.menu_hr_attendance_timesheet": "Bảng công",
            "hr_attendance_portal.action_hr_attendance_timesheet": "Bảng công",
            "hr_attendance_portal.menu_hr_overtime_to_approve": "Cần xử lý",
            "hr_attendance_portal.action_hr_overtime_to_approve": "Cần xử lý",
            "hr_attendance_portal.menu_hr_attendance_event": "Cần xác minh",
            "hr_attendance_portal.action_hr_attendance_event": "Cần xác minh",
            "hr_attendance_portal.menu_hr_overtime_approved": "Đã duyệt",
            "hr_attendance_portal.action_hr_overtime_approved": "Đã duyệt",
            "hr_attendance_portal.menu_hr_cross_site_attendance": "Vào A ra B",
            "hr_attendance_portal.action_hr_cross_site_attendance": "Vào A ra B",
            "hr_attendance_portal.menu_hr_attendance_more": "Khác",
            "hr_attendance_portal.menu_site_captain_event": "Tất cả các lượt",
            "hr_attendance_portal.action_site_captain_event": "Tất cả các lượt",
            "hr_attendance_portal.menu_hr_officer_all_events": "Tất cả các lượt",
            "hr_attendance_portal.menu_hr_attendance_face_enrollment": "Lịch sử khuôn mặt",
            "hr_attendance_portal.action_hr_attendance_face_enrollment": "Lịch sử khuôn mặt",
            "hr_attendance_portal.menu_hr_attendance_location_import": "Nhập vùng chấm công",
            "hr_attendance_portal.action_hr_attendance_location_import": "Nhập vùng chấm công",
        }
        for xmlid, label in labels.items():
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if record:
                record.with_context(lang="vi_VN").write({"name": label})

    @api.model
    def _sync_session_vietnamese_labels(self):
        """Fill Vietnamese labels that a normal upgrade leaves in English."""
        if not self._kv_vi_lang_active():
            return  # Odoo 19 raises on inactive lang in context
        field_labels = {
            "hr_attendance_portal.field_hr_attendance__work_status": "Làm việc",
            "hr_attendance_portal.field_hr_attendance__recognized_regular_hours": "Giờ được công nhận",
            "hr_attendance_portal.field_hr_attendance__session_state": "Trạng thái ca",
            "hr_attendance_portal.field_hr_attendance__exception_code": "Lý do cần xử lý",
            "hr_attendance_portal.field_hr_attendance__raw_elapsed_hours": "Tổng giờ thô",
            "hr_attendance_portal.field_hr_attendance__standard_hours": "Giờ chuẩn",
            "hr_attendance_portal.field_hr_attendance__overtime_candidate_hours": "Giờ làm thêm đề xuất",
            "hr_attendance_portal.field_hr_attendance__overtime_state": "Trạng thái làm thêm",
            "hr_attendance_portal.field_hr_attendance__payroll_regular_hours": "Giờ công tính lương",
            "hr_attendance_portal.field_hr_attendance__payroll_overtime_hours": "Giờ làm thêm tính lương",
            "hr_attendance_portal.field_hr_attendance__captain_approved_hours": "Giờ đội trưởng duyệt",
            "hr_attendance_portal.field_hr_attendance__captain_overtime_reason": "Lý do đội trưởng",
            "hr_attendance_portal.field_hr_attendance__captain_approved_at": "Đội trưởng duyệt lúc",
            "hr_attendance_portal.field_hr_attendance__hr_reviewed_at": "Đội trưởng đã duyệt lúc",
            "hr_attendance_portal.field_hr_attendance__approved_list_status": "Trạng thái",
            "hr_attendance_portal.field_hr_attendance__effective_check_in": "Giờ vào đã chỉnh sửa",
            "hr_attendance_portal.field_hr_attendance__effective_check_out": "Giờ ra đã chỉnh sửa",
            "hr_attendance_portal.field_hr_attendance__validating_department_id": "Bãi duyệt ca",
            "hr_attendance_portal.field_hr_attendance__is_cross_site": "Ca chuyển bãi",
            "hr_attendance_portal.field_hr_attendance__captain_visibility_role": "Vai trò xem ca",
        }
        selection_labels = {
            "hr_attendance_portal.selection__hr_attendance__session_state__active": "Đang mở",
            "hr_attendance_portal.selection__hr_attendance__session_state__pending_review": "Cần xử lý",
            "hr_attendance_portal.selection__hr_attendance__session_state__validated": "Hợp lệ",
            "hr_attendance_portal.selection__hr_attendance__session_state__denied": "Từ chối",
            "hr_attendance_portal.selection__hr_attendance__session_state__modification_pending": "Chờ điều chỉnh",
            "hr_attendance_portal.selection__hr_attendance__session_state__corrected": "Đã điều chỉnh",
            "hr_attendance_portal.selection__hr_attendance__session_state__closed": "Đã chốt",
            "hr_attendance_portal.selection__hr_attendance__exception_code__none": "Không",
            "hr_attendance_portal.selection__hr_attendance__exception_code__missing_checkout": "Quên giờ ra",
            "hr_attendance_portal.selection__hr_attendance__exception_code__excessive_duration": "Vượt giờ chuẩn",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__not_required": "Không có",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__pending_captain": "Chờ đội trưởng",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__pending_hr_review": "Chờ nhân sự",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__captain_rejected": "Đội trưởng từ chối",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__captain_reviewed": "Đội trưởng đã duyệt",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__hr_discrepancy": "Nhân sự thấy lệch",
            "hr_attendance_portal.selection__hr_attendance__overtime_state__closed": "Đã chốt",
            "hr_attendance_portal.selection__hr_attendance__work_status__at_work": "Đang làm việc",
            "hr_attendance_portal.selection__hr_attendance__work_status__finished": "Đã kết thúc",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__pending_hr": "Chờ nhân sự",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__pending_captain": "Chờ đội trưởng",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__captain_reviewed": "Đội trưởng đã duyệt",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__hr_discrepancy": "Nhân sự thấy lệch",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__captain_rejected": "Đội trưởng từ chối",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__corrected": "Đã điều chỉnh",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__correction_rejected": "Từ chối điều chỉnh",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__denied": "Từ chối",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__closed": "Đã chốt",
            "hr_attendance_portal.selection__hr_attendance__approved_list_status__done": "Hợp lệ",
            "hr_attendance_portal.selection__hr_attendance__captain_visibility_role__owner": "Bãi duyệt",
            "hr_attendance_portal.selection__hr_attendance__captain_visibility_role__mirror": "Theo dõi (chỉ xem)",
            "hr_attendance_portal.selection__hr_attendance_hour_decision__decision_type__transfer_validating": "Chuyển quyền bãi chủ",
        }
        for xmlid, label in field_labels.items():
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if record:
                record.with_context(lang="vi_VN").write({"field_description": label})
        for xmlid, label in selection_labels.items():
            record = self.env.ref(xmlid, raise_if_not_found=False)
            if record:
                record.with_context(lang="vi_VN").write({"name": label})
        self._sync_edge_case_vietnamese_labels()
        self.env["hr.attendance"]._release_reviewed_overtime_sessions()

    @api.model
    def _sync_edge_case_vietnamese_labels(self):
        """Vietnamese labels for the captain session, overtime, and correction dialogs."""
        if not self._kv_vi_lang_active():
            return  # Odoo 19 raises on inactive lang in context
        field_labels = {
            ("hr.attendance.hour.wizard", "decision_type"): "Loại quyết định",
            ("hr.attendance.hour.wizard", "hours"): "Giờ được công nhận",
            ("hr.attendance.hour.wizard", "reason"): "Lý do",
            ("hr.attendance.overtime.bulk.wizard", "shift_count"): "Số ca",
            ("hr.attendance.overtime.bulk.wizard", "reason"): "Lý do",
            ("hr.attendance.reduce.bulk.wizard", "shift_count"): "Số ca",
            ("hr.attendance.reduce.bulk.wizard", "hours"): "Giờ được công nhận",
            ("hr.attendance.reduce.bulk.wizard", "reason"): "Lý do",
            ("hr.attendance.checkout.wizard", "check_out"): "Giờ ra",
            ("hr.attendance.correction.bulk.wizard", "correction_type"): "Mốc giờ",
            ("hr.attendance.correction.bulk.wizard", "reason"): "Lý do",
            ("hr.attendance.correction.bulk.line", "employee_id"): "Nhân viên",
            ("hr.attendance.correction.bulk.line", "check_in"): "Giờ vào",
            ("hr.attendance.correction.bulk.line", "check_out"): "Giờ ra",
            ("hr.attendance.correction.bulk.line", "proposed_value"): "Giờ đề xuất",
            ("hr.attendance.checkout.wizard", "reason"): "Lý do",
            ("hr.attendance.hour.decision", "attendance_id"): "Ca",
            ("hr.attendance.hour.decision", "decision_type"): "Quyết định",
            ("hr.attendance.hour.decision", "regular_before"): "Giờ trước",
            ("hr.attendance.hour.decision", "regular_after"): "Giờ sau",
            ("hr.attendance.hour.decision", "reason"): "Lý do",
            ("hr.attendance.hour.decision", "user_id"): "Người quyết định",
            ("hr.attendance.hour.decision", "decided_at"): "Thời điểm",
            ("hr.attendance.hour.decision", "role"): "Vai trò",
            ("hr.attendance.overtime.wizard", "rejected"): "Từ chối làm thêm",
            ("hr.attendance.overtime.wizard", "hours"): "Giờ làm thêm duyệt",
            ("hr.attendance.overtime.wizard", "reason"): "Lý do",
            ("hr.attendance.overtime.hr.wizard", "discrepancy"): "Lệch số liệu",
            ("hr.attendance.overtime.hr.wizard", "hours"): "Giờ làm thêm tính lương",
            ("hr.attendance.overtime.hr.wizard", "note"): "Ghi chú đối chiếu",
            ("hr.attendance.overtime.case", "attendance_id"): "Ca",
            ("hr.attendance.overtime.case", "candidate_hours"): "Giờ làm thêm đề xuất",
            ("hr.attendance.overtime.case", "captain_hours"): "Giờ đội trưởng duyệt",
            ("hr.attendance.overtime.case", "hr_hours"): "Giờ nhân sự duyệt",
            ("hr.attendance.overtime.case", "payroll_hours"): "Giờ làm thêm tính lương",
            ("hr.attendance.overtime.case", "state"): "Trạng thái",
            ("hr.attendance.overtime.case", "captain_user_id"): "Đội trưởng",
            ("hr.attendance.overtime.case", "captain_at"): "Đội trưởng duyệt lúc",
            ("hr.attendance.overtime.case", "captain_reason"): "Lý do đội trưởng",
            ("hr.attendance.overtime.case", "hr_user_id"): "Nhân sự",
            ("hr.attendance.overtime.case", "hr_at"): "Nhân sự đối chiếu lúc",
            ("hr.attendance.overtime.case", "hr_note"): "Ghi chú nhân sự",
            ("hr.attendance.overtime.case", "decision_ids"): "Các quyết định",
            ("hr.attendance.overtime.decision", "decision_type"): "Quyết định",
            ("hr.attendance.overtime.decision", "hours_before"): "Giờ trước",
            ("hr.attendance.overtime.decision", "hours_after"): "Giờ sau",
            ("hr.attendance.overtime.decision", "reason"): "Lý do",
            ("hr.attendance.overtime.decision", "user_id"): "Người quyết định",
            ("hr.attendance.overtime.decision", "decided_at"): "Thời điểm",
            ("hr.attendance.correction.wizard", "adjustment_mode"): "Cách điều chỉnh",
            ("hr.attendance.correction.wizard", "proposed_check_in"): "Giờ vào",
            ("hr.attendance.correction.wizard", "proposed_check_out"): "Giờ ra",
            ("hr.attendance.correction.wizard", "recognized_hours"): "Tổng giờ công nhận",
            ("hr.attendance.correction.wizard", "reason"): "Lý do",
            ("hr.attendance.correction", "attendance_id"): "Ca",
            ("hr.attendance.correction", "correction_type"): "Mốc giờ",
            ("hr.attendance.correction", "original_value"): "Giờ gốc",
            ("hr.attendance.correction", "proposed_value"): "Giờ đề xuất",
            ("hr.attendance.correction", "applied_value"): "Giờ đã áp dụng",
            ("hr.attendance.correction", "reason"): "Lý do",
            ("hr.attendance.correction", "requester_id"): "Người yêu cầu",
            ("hr.attendance.correction", "requested_at"): "Thời điểm yêu cầu",
            ("hr.attendance.correction", "state"): "Trạng thái",
            ("hr.attendance.correction", "decider_id"): "Người quyết định",
            ("hr.attendance.correction", "decided_at"): "Thời điểm",
            ("hr.attendance.correction", "decision_reason"): "Lý do quyết định",
            ("hr.attendance.timesheet.wizard", "department_id"): "Bãi xe",
            ("hr.attendance.timesheet.wizard", "date_from"): "Từ ngày",
            ("hr.attendance.timesheet.wizard", "date_to"): "Đến ngày",
            ("hr.attendance.location", "zone_ids"): "Vùng đa giác",
            ("hr.attendance.location", "vertex_ids"): "Điểm ranh giới",
            ("hr.attendance.location", "vertex_editor"): "Vùng chấm công",
            ("hr.attendance.location", "fence_mode"): "Kiểu vùng",
            ("hr.attendance.location", "zone_count"): "Số vùng",
            ("hr.attendance.location", "google_maps_api_key"): "Khóa API Google Maps",
            ("hr.attendance.location", "captain_ids"): "Đội trưởng",
            ("hr.attendance.location", "linked_department_ids"): "Phòng ban",
            ("hr.attendance.location.zone", "vertex_ids"): "Điểm",
            ("hr.attendance.location.zone", "point_count"): "Số điểm",
            ("hr.attendance.location.import.wizard", "data_file"): "Tệp CSV hoặc Excel",
            ("hr.attendance.location.import.wizard", "filename"): "Tên tệp",
            ("hr.attendance.location.import.wizard", "result_log"): "Kết quả",
            ("hr.attendance.face.enrollment", "employee_id"): "Nhân viên",
            ("hr.attendance.face.enrollment", "employee_name"): "Tên nhân viên",
            ("hr.attendance.face.enrollment", "user_id"): "Người đổi",
            ("hr.attendance.face.enrollment", "changed_at"): "Thời điểm",
            ("hr.attendance.face.enrollment", "source"): "Nguồn",
            ("hr.attendance.face.enrollment", "image"): "Ảnh khuôn mặt",
            ("hr.attendance.face.enrollment", "previous_enrollment_id"): "Lần đăng ký trước",
            ("hr.attendance.face.enrollment", "note"): "Ghi chú",
            ("hr.attendance.event", "face_enrollment_id"): "Mặt đã dùng để so",
            ("hr.attendance.event", "face_check_skipped"): "Không so mặt",
            ("hr.employee", "attendance_face_enrollment_id"): "Lần đăng ký đang dùng",
            ("hr.employee", "attendance_face_enrollment_ids"): "Lịch sử khuôn mặt",
            ("hr.attendance.correction.wizard", "elapsed_hours"): "Thời lượng ca",
            ("res.company", "attendance_google_maps_api_key"): "Khóa API Google Maps",
        }
        selection_labels = {
            ("hr.attendance.hour.wizard", "decision_type"): {
                "deny_session": "Từ chối ca",
                "reduce_regular": "Điều chỉnh giờ công",
                "restore_session": "Khôi phục ca",
                "undo_deny": "Hoàn tác từ chối",
            },
            ("hr.attendance.hour.decision", "decision_type"): {
                "deny_session": "Từ chối ca",
                "reduce_regular": "Điều chỉnh giờ công",
                "restore_session": "Khôi phục ca",
                "undo_deny": "Hoàn tác từ chối",
                "confirm_checkout": "Xác nhận giờ ra",
            },
            ("hr.attendance.hour.decision", "role"): {
                "captain": "Đội trưởng",
                "hr": "Nhân sự",
            },
            ("hr.attendance.correction.wizard", "adjustment_mode"): {
                "punch": "Sửa giờ vào / giờ ra",
                "recognized": "Nhập tổng giờ công nhận",
            },
            ("hr.attendance.correction.bulk.wizard", "correction_type"): {
                "check_in": "Giờ vào",
                "check_out": "Giờ ra",
            },
            ("hr.attendance.correction", "correction_type"): {
                "check_in": "Giờ vào",
                "check_out": "Giờ ra",
            },
            ("hr.attendance.correction", "state"): {
                "pending": "Chờ duyệt",
                "approved": "Đã duyệt",
                "rejected": "Từ chối",
            },
            ("hr.attendance.overtime.case", "state"): {
                "not_required": "Không có",
                "pending_captain": "Chờ đội trưởng",
                "pending_hr_review": "Chờ nhân sự",
                "captain_rejected": "Đội trưởng từ chối",
                "captain_reviewed": "Đội trưởng đã duyệt",
                "hr_discrepancy": "Nhân sự thấy lệch",
                "closed": "Đã chốt",
            },
            ("hr.attendance.overtime.decision", "decision_type"): {
                "captain_approve": "Đội trưởng duyệt",
                "captain_reject": "Đội trưởng từ chối",
                "hr_review": "Nhân sự đối chiếu",
                "hr_discrepancy": "Nhân sự thấy lệch",
            },
            ("hr.attendance.location", "fence_mode"): {
                "circle": "Hình tròn",
                "polygon": "Đa giác",
            },
            ("hr.attendance.event", "failure_reason_code"): {
                "unknown_location": "Không xác định được nơi làm việc",
                "attendance_conflict": "Trùng ca chấm công",
            },
            ("hr.attendance.face.enrollment", "source"): {
                "already_enrolled": "Mặt đang lưu",
                "face_image": "Ảnh khuôn mặt",
                "register_button": "Nút đăng ký",
                "hr_photo": "Ảnh hồ sơ",
                "department_change": "Đổi phòng ban",
                "clear": "Xóa mặt",
            },
        }
        Fields = self.env["ir.model.fields"].sudo()
        Selection = self.env["ir.model.fields.selection"].sudo()
        for (model, name), label in field_labels.items():
            field = Fields._get(model, name)
            if field:
                field.with_context(lang="vi_VN").write({"field_description": label})
        for (model, name), values in selection_labels.items():
            field = Fields._get(model, name)
            if not field:
                continue
            for value, label in values.items():
                selection = Selection.search([
                    ("field_id", "=", field.id),
                    ("value", "=", value),
                ], limit=1)
                if selection:
                    selection.with_context(lang="vi_VN").write({"name": label})

        terms = {
            "Deny Session": "Từ chối ca",
            "Deny this shift?": "Từ chối ca này?",
            "Reduce Hours": "Giảm giờ",
            "Reduce Selected Hours": "Giảm giờ đã chọn",
            "Adjust Work Hours": "Điều chỉnh giờ công",
            "Review Overtime": "Duyệt làm thêm",
            "Approve Selected Overtime": "Duyệt làm thêm đã chọn",
            "Reject Selected Overtime": "Từ chối làm thêm đã chọn",
            "Request Time Correction": "Xin điều chỉnh giờ",
            "Use one method: edit punch times to recompute hours, or set the recognized total.": "Chọn một cách: sửa giờ vào/ra để hệ thống tính lại, hoặc nhập tổng giờ công nhận.",
            "Check-in / check-out": "Giờ vào / giờ ra",
            "Recognized total": "Tổng giờ công nhận",
            "-0.5h": "−0,5h",
            "-1h": "−1h",
            "+0.5h": "+0,5h",
            "+1h": "+1h",
            "HR Overtime Review": "Nhân sự đối chiếu làm thêm",
            "Restore Session": "Khôi phục ca",
            "Undo Deny": "Hoàn tác từ chối",
            "Close Session": "Chốt ca",
            "Reopen Session": "Bỏ chốt",
            "Reopen this shift?": "Bỏ chốt ca này?",
            "Hour Decisions": "Quyết định giờ",
            "Time Corrections": "Điều chỉnh giờ",
            "Confirm": "Xác nhận",
            "Confirm Checkout": "Xác nhận giờ ra",
            "Checkout Time": "Giờ ra",
            "Cancel": "Hủy",
            "Send to HR": "Gửi nhân sự",
            "Proposed times": "Giờ đề xuất",
            "Proposed Time": "Giờ đề xuất",
            "Approve": "Duyệt",
            "Reject": "Từ chối",
            "Overtime Hours": "Giờ làm thêm",
            "Overtime To Review": "Làm thêm cần duyệt",
            "Overtime From 1 Hour": "Vượt chuẩn từ 1 giờ",
            "Overtime Under 1 Hour": "Tăng ca dưới 1 giờ",
            "Hide Shifts Under 25 Minutes": "Ẩn ca dưới 25 phút",
            "Pending Review": "Cần xử lý",
            "Missing Checkout": "Quên giờ ra",
            "Session Status": "Trạng thái ca",
            "Exception": "Lý do cần xử lý",
            "Worked Time": "Giờ làm",
            "Worked Extra Hours": "Giờ làm thêm (thực tế)",
            "Extra Hours": "Giờ làm thêm",
            "Check In": "Giờ vào",
            "Check Out": "Giờ ra",
            "Currently Working": "Đang làm việc",
            "Localisation": "Vị trí",
            "GPS Coordinates": "Tọa độ GPS",
            "View on Maps": "Xem trên bản đồ",
            "Mode": "Cách chấm",
            "IP Address": "Địa chỉ IP",
            "Browser": "Trình duyệt",
            "Employee attendances": "Chi tiết ca",
            "Check-in Photo": "Ảnh lúc vào",
            "Check-out Photo": "Ảnh lúc ra",
            "Events": "Lượt chấm",
            "Time In": "Giờ vào",
            "Time Out": "Giờ ra",
            "Status": "Trạng thái",
            "Reason": "Lý do",
            "Captain Hours": "Giờ đội trưởng duyệt",
            "Captain Reason": "Lý do đội trưởng",
            "Review Note": "Ghi chú nhân sự",
            "Shifts": "Số ca",
            "Export Timesheet": "Xuất bảng công",
            "Load Timesheet": "Xem bảng công",
            "Timesheet Preview": "Bảng công tổng",
            "Timesheet": "Bảng công",
            "Cross-Site Shifts": "Vào A ra B",
            "Transfer Validating Lot": "Chuyển quyền bãi chủ",
            "Cross-Site": "Chuyển bãi",
            "My Validating Lot": "Ca bãi tôi duyệt",
            "Needs Processing": "Cần xử lý",
            "Approved Shifts": "Đã duyệt",
            "Payroll Regular": "Giờ công tính lương",
            "Reason for all selected shifts": "Lý do cho các ca đã chọn",
            "Sessions To Review": "Ca cần xử lý",
            "Polygon zones": "Vùng đa giác",
            "Departments": "Phòng ban",
            "Face Enrollment": "Lịch sử khuôn mặt",
            "Register Face": "Đăng ký khuôn mặt",
            "Face Photo": "Ảnh khuôn mặt",
            "Cleared": "Xóa mặt",
            "HR Photo": "Ảnh hồ sơ",
            "Changed By": "Người đổi",
            "Source": "Nguồn",
            "Import workplace fences": "Nhập vùng chấm công",
            "Import": "Nhập",
            "Close": "Đóng",
            "Standard hours per day": "Giờ chuẩn mỗi ngày",
            "Overtime cap per session": "Trần giờ làm thêm mỗi ca",
            "Missing checkout threshold": "Ngưỡng quên giờ ra",
            "Outside workplace fence": "Ngoài vùng chấm công",
            "Google Maps API key": "Khóa API Google Maps",
            "<span> minutes</span>": "<span> phút</span>",
            "<span> attempts /</span>": "<span> lần /</span>",
            "<span> attempts per window</span>": "<span> lần trong khoảng</span>",
            "Hours of one employee on the same day are added together. Only the excess over this standard is an overtime candidate, and it is not payroll overtime until a captain approves it.": "Cộng giờ của một nhân viên trong cùng ngày. Chỉ phần vượt giờ chuẩn này là giờ làm thêm đề xuất, và chưa tính lương cho đến khi đội trưởng duyệt.",
            "Maximum overtime a captain may approve for one session.": "Số giờ làm thêm tối đa đội trưởng được duyệt cho một ca.",
            "Flag an open session after this many hours. The system does not invent a checkout.": "Đánh dấu ca còn mở sau số giờ này. Hệ thống không tự điền giờ ra.",
            "Used on the workplace form to click 4 or 5 fence points. Restrict the key to this site.": "Dùng trên form địa điểm để chấm 4 hoặc 5 điểm ranh giới. Hãy giới hạn khóa cho đúng trang này.",
            "A workplace may have several polygon zones. Check-in is valid inside any zone.\n                                Import CSV with the same name on multiple rows to load more than one zone.": "Một địa điểm có thể có nhiều vùng đa giác. Chấm công hợp lệ khi đứng trong bất kỳ vùng nào.\n                                Nhập CSV cùng tên trên nhiều dòng để tải thêm vùng.",
            "CSV or Excel (.xlsx) columns: WKT, name, description.\n                    WKT is POLYGON ((longitude latitude, ...)).\n                    The name matches a department; its workplace fence is replaced.\n                    Several rows with the same name become several polygon zones on that workplace.\n                    description is used as the zone name. Each polygon needs at least 4 points.": "Cột CSV hoặc Excel (.xlsx): WKT, name, description.\n                    WKT có dạng POLYGON ((kinh độ vĩ độ, ...)).\n                    Tên khớp một phòng ban; vùng chấm công của địa điểm đó được thay.\n                    Nhiều dòng cùng tên thành nhiều vùng đa giác trên địa điểm đó.\n                    description là tên vùng. Mỗi đa giác cần ít nhất 4 điểm.",
        }
        for xmlid in (
            "hr_attendance_portal.view_hr_attendance_form_portal",
            "hr_attendance_portal.view_hr_attendance_hour_wizard_form",
            "hr_attendance_portal.view_hr_attendance_overtime_wizard_form",
            "hr_attendance_portal.view_hr_attendance_overtime_bulk_wizard_form",
            "hr_attendance_portal.view_hr_attendance_overtime_hr_wizard_form",
            "hr_attendance_portal.view_hr_attendance_checkout_wizard_form",
            "hr_attendance_portal.view_hr_attendance_correction_wizard_form",
            "hr_attendance_portal.view_hr_attendance_reduce_bulk_wizard_form",
            "hr_attendance_portal.view_hr_attendance_correction_bulk_wizard_form",
            "hr_attendance_portal.view_hr_attendance_correction_form",
            "hr_attendance_portal.view_attendance_search_captain",
            "hr_attendance_portal.view_attendance_tree_portal",
            "hr_attendance_portal.view_attendance_tree_captain",
            "hr_attendance_portal.view_attendance_tree_captain_session",
            "hr_attendance_portal.view_attendance_tree_hr_overtime",
            "hr_attendance_portal.view_attendance_tree_overtime_approved",
            "hr_attendance_portal.view_hr_attendance_overtime_hr_bulk_wizard_form",
            "hr_attendance_portal.view_hr_attendance_form_captain",
            "hr_attendance_portal.view_hr_attendance_timesheet_wizard_form",
            "hr_attendance_portal.view_hr_attendance_validating_transfer_wizard_form",
            "hr_attendance_portal.view_attendance_tree_cross_site_hr",
            "hr_attendance_portal.view_hr_attendance_location_form",
            "hr_attendance_portal.view_hr_attendance_location_import_wizard_form",
            "hr_attendance_portal.view_employee_form_attendance_portal",
            "hr_attendance_portal.view_hr_attendance_face_enrollment_list",
            "hr_attendance_portal.view_hr_attendance_face_enrollment_form",
            "hr_attendance_portal.view_hr_attendance_face_enrollment_search",
            "hr_attendance_portal.view_hr_attendance_event_form",
            "hr_attendance_portal.view_hr_attendance_event_list",
            "hr_attendance_portal.res_config_settings_view_form_attendance_portal",
        ):
            view = self.env.ref(xmlid, raise_if_not_found=False)
            if view:
                view.sudo().update_field_translations("arch_db", {"vi_VN": terms})
        self._sync_valid_attendance_label()
