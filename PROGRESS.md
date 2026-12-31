# PROGRESS.md — Kiến Việt Odoo 19

Trạng thái và vài mục nhật ký gần nhất. Mục cũ: `docs/archive/progress-2026-12.md`. Việc còn mở: `feature_list.json`.

Mỗi thay đổi ghi một mục ngắn: đổi gì, test nào đã chạy và ở đâu, còn phải làm gì trước khi deploy. Khi file quá khoảng 80 dòng, chuyển mục cũ sang `docs/archive/`.

## Trạng thái hiện tại

- Nhánh làm việc: `19.0-upgrade`. PR luôn trỏ vào nhánh này của `hmmm3012/KV-odoo`, không phải `odoo/odoo`.
- Test runtime trên máy cá nhân: `./scripts/local-verify.sh <module>` (DB trắng). Trước mọi lần deploy vẫn bắt buộc `./scripts/agent-verify.sh` trên server công ty.
- Bản đang chạy trên staging và production: xem manifest trong release store trên server (`docs/RELEASES.md`), không ghi lại ở đây.
- Còn chờ từ các mục cũ: thử thiết bị thật cho camera portal (zoom preview, ảnh full-frame, `face_too_close`) và hiệu chỉnh ngưỡng rà soát ảnh chụp lại màn hình bằng ảnh thật.

## Nhật ký

### 2026-12-31 — Bridge: ca cần xử lý, kiểm tra trước khi lập đề xuất, tra cứu cho nhân sự

- `needs_action` / `missing_checkout` của `/attendance/yard-queue` không còn tính người đang làm việc: ca chưa có giờ ra chỉ tính khi đã mở quá số giờ cấu hình của công ty. Giới hạn tính lúc hỏi, chung hàm `_checkout_overdue()` với job hằng giờ. `include_previous_day=1` lấy thêm ca bắt đầu hôm trước.
- Thêm `POST /attendance/proposals/check`: ghi thử bằng hàm ghi thật rồi hoàn tác, trả mã lý do nếu Odoo sẽ từ chối; không kiểm được thì trả `not_checked`. Quyền không đổi.
- Thêm cho nhân sự: `include_former=1` trên `/employees`, `/employees/birthdays`, `/contracts/ending` (route cuối cần quyền quản lý hợp đồng).
- Phiên bản: `hr_attendance_portal` 19.0.1.3.74, `hr_attendance_bridge` 19.0.1.14.0, `hr_attendance_offsystem` 19.0.1.1.6.
- Test local: `local-verify` bridge 157 đạt; bridge, portal, offsystem, chatbot chạy chung: 498 trên 499 đạt, còn `test_cron_processes_one_chunk` trượt vì chạy trong giờ nghỉ 15:45–17:15 của job soát ảnh, không liên quan thay đổi này. Chưa deploy staging/production.

### 2026-12-31 — HR được chuyển bãi duyệt của mọi ca, không cần ca vào A ra B

- Trước đây nút/nghiệp vụ `Chuyển quyền bãi chủ` chỉ mở khi `is_cross_site` (bãi vào khác bãi ra) và wizard chỉ cho chọn bãi vào/bãi ra.
- Sửa `hr_attendance_portal` 19.0.1.3.73: bỏ điều kiện `is_cross_site` ở `action_open_transfer_validating_wizard` và `action_hr_transfer_validating_department`; wizard cho chọn mọi bãi/phòng ban user HR được xem; nút hiện trên form và bảng công cho mọi ca của HR (không gồm đội trưởng). Vẫn ghi audit `transfer_validating` và kiểm tra quyền đọc bãi mới.
- Test local: `local-verify hr_attendance_portal` 292 test đạt (1 skip), gồm test HR chuyển ca thường sang bãi khác và nút hiện trên form/bảng công; `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-31 — Sửa lỗi HR mở trang Chốt công ngoài thiếu Bãi xe mặc định

- Nguyên nhân: `hr.attendance.offsystem.hub.default_get` chỉ điền `department_id` khi user có đúng 1 phòng ban được ủy quyền; HR/admin nhiều hoặc không giới hạn phòng ban bị NULL `department_id` → `create({})` lỗi `not-null`.
- Thêm `hr.attendance.offsystem.close._default_offsystem_department()`: chọn bãi đầu tiên user được xem, ưu tiên phòng có `attendance_location_id`; dùng trong `default_get` của hub.
- Test local: `local-verify hr_attendance_offsystem` 28 test đạt (thêm test HR và đội trưởng nhiều bãi mở hub); `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-31 — HR được tạo chốt công ngoài cho nhân viên bãi xe khác

- Trước đây mọi tài khoản đều bị chặn `Nhân viên không thuộc bãi xe đã chọn`; form cũng lọc `employee_id` theo `department_id`.
- Sửa `hr.attendance.offsystem.close` (19.0.1.1.4): chỉ tài khoản HR (`hr.group_hr_user` / người phụ trách chấm công / admin, không gồm đội trưởng) được bỏ kiểm tra nhân viên thuộc bãi đã chọn; thêm computed `allow_foreign_employee` để form HR cho chọn mọi nhân viên, đội trưởng vẫn lọc theo bãi xe của mình. Ca tạo ra vẫn ghi nhận công tại bãi đã chọn (ví dụ nhân sự TDP chốt công qua DIL hỗ trợ).
- Test local: `local-verify hr_attendance_offsystem` 27 test đạt, gồm test HR tạo ca khác bãi, đội trưởng vẫn bị chặn và domain theo cờ HR; `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-28 — HR xuất bảng công nhiều bãi xe trong cùng một file, mỗi bãi một trang

- Thêm `department_ids` (Many2many) + `can_export_multi_lot` trên wizard Bảng công, chỉ hiện với tài khoản HR/người phụ trách chấm công (`hr_attendance.group_hr_attendance_officer` hoặc `base.group_system`).
- Chọn nhiều bãi trong `Xuất nhiều bãi xe` sẽ tải **một file Excel duy nhất**, mỗi bãi một worksheet (tên trang lấy theo tên bãi, tự chống trùng/cắt 31 ký tự). Bỏ trống vẫn xuất bãi đang xem như cũ; tên file nhiều bãi `BCC <kỳ> - Nhieu bai.xlsx`.
- Tài khoản đội trưởng không dùng được trường này; nếu gửi RPC kèm `department_ids` sẽ bị `AccessError`. Xuất một bãi và bridge/chatbot giữ nguyên hành vi.
- Kiểm tra: `local-verify hr_attendance_portal` 291 test đạt (1 skip), `hr_attendance_bridge` (TestAttendanceBridgeTimesheetExport) 6 đạt, `init.sh` đạt. Chưa deploy staging/production; gộp cùng bản sửa avatar đội trưởng `.71` khi deploy.

### 2026-12-28 — Hiện avatar nhân viên bãi khác đến hỗ trợ trên danh sách chấm công của đội trưởng

- Nguyên nhân: view chấm công dùng widget `many2one_avatar_employee`; với tài khoản đội trưởng (không có `hr.group_hr_user`) widget này đổi quan hệ sang `hr.employee.public`. Record rule `hr_department_access` chỉ mở `hr.employee.public` theo phòng ban của đội trưởng, nên ảnh `/web/image/hr.employee.public/<id>/avatar_128` của nhân viên bãi khác đến hỗ trợ bị trả placeholder. Trong khi đó `hr.employee` đã cho đội trưởng đọc người có chấm công tại bãi mình.
- Sửa `view_attendance_tree_captain`, `view_hr_attendance_form_captain`, `view_attendance_tree_portal`, `view_hr_attendance_form_portal` ép `employee_id` dùng `widget="many2one_avatar_user"` (quan hệ `hr.employee`), giữ nguyên quyền xem.
- Test local: `local-verify hr_attendance_portal --tags TestAttendancePortalSecurity` 17 đạt; thêm test đọc avatar nhân viên hỗ trợ khác phòng ban và kiểm tra view đội trưởng/portal dùng `many2one_avatar_user`; `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-28 — Sửa lỗi biên dịch template OWL màn Nhập lịch OFF

- Nguyên nhân: biểu thức `t-att-class` của icon trong `off_calendar.xml` dùng `or`/`not` kiểu Python nên OWL không biên dịch được template `hr_attendance_portal.OffCalendar` (Uncaught Promise > OwlError).
- Chuyển sang getter JS `lockIcon` trong `off_calendar.js` và dùng `t-att-class="lockIcon"` trong template; không đổi nghiệp vụ.
- Test local: `init.sh` đạt; kiểm tra cú pháp JS/XML đạt. Chưa deploy staging/production.

### 2026-12-28 — Thêm công tắc bật/tắt chốt lịch OFF

- Thêm `res.company.off_schedule_lock_enabled` (mặc định bật) và trường tương ứng trong Cài đặt > Chấm công > Lịch OFF; khi tắt thì ẩn ô ngày chốt.
- Khi tắt: `hr.department.off._check_off_month_open()` bỏ chặn tháng, đội trưởng được tạo/sửa/xóa lịch OFF mọi tháng; `off_calendar_load()` trả `lock.enabled=False`, `locked=False`, giao diện không khóa và báo “Chốt lịch OFF đang tắt…”.
- Test local: `local-verify hr_attendance_portal` (TestDepartmentStructure) 14 đạt, gồm test tắt chốt thì đội trưởng sửa được tháng đã qua; `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-28 — Hiện ca bị từ chối / 0 giờ trên bảng công và hướng dẫn xử lý khi chốt công ngoài trùng ca

- Nguyên nhân: bảng công loại hẳn ca `denied` khỏi `_timesheet_attendances()`; ca dưới 25 phút (làm tròn 0 giờ) hoặc ca bị từ chối vẫn có trong ô nhưng bị CSS `kv-blank` làm trong suốt. Vì vậy ca vẫn chặn `hr.attendance` và báo “đã có chấm công” khi tạo chốt công ngoài nhưng user không thấy để sửa.
- Sửa `hr_attendance_portal` 19.0.1.3.68: bảng công giữ liên kết mọi ca trong ngày (kể cả `denied`), giờ công vẫn chỉ cộng payroll; ô có ca nhưng 0 giờ hiển thị số `0` (class `kv-day-zero`, tooltip “Có ca 0 giờ — bấm để xem”) để mở ca và Hoàn tác từ chối / Khôi phục / Điều chỉnh giờ công. Panel nhiều ca ghi chú thêm “Từ chối”.
- Sửa `hr_attendance_offsystem` 19.0.1.1.3: thông báo trùng giờ nêu rõ ca đang bị từ chối hay ca 0 giờ (quá ngắn / thiếu giờ ra) và chỉ cách mở bảng công bấm ô `0` để sửa; thêm nút Hoàn tác từ chối / Khôi phục ca cho bản ghi chốt công ngoài đã bị từ chối.
- Test local: `local-verify hr_attendance_offsystem` 24 đạt; `local-verify hr_attendance_portal` 287 đạt (1 skip), trong đó có test ca bị từ chối và ca 10 phút hiện ô 0, test thông báo trùng ca và mở wizard undo/restore từ chốt công ngoài. Chưa deploy staging/production.

### 2026-12-28 — Sửa lỗi HR/admin mở trang KPI không tạo được hub do thiếu bãi mặc định

- Log production 02:06–02:07 UTC: `action_open_kpi_hub` gọi `create({})` nhưng `default_get` chỉ điền `department_id` khi user có đúng 1 phòng được ủy quyền; HR/admin (và đội trưởng nhiều bãi) bị NULL `department_id`, insert lỗi `not-null` → không mở được trang KPI.
- Thêm `hr.kpi.monthly.sheet._default_kpi_department()`: chọn bãi đầu tiên user được xem, ưu tiên phòng có `attendance_location_id`; fallback phòng đầu tiên. Dùng trong `default_get` của `hr.kpi.hub` và `hr.kpi.daily.wizard`.
- Thêm test cho HR user và đội trưởng nhiều bãi mở hub thành công; `local-verify hr_attendance_kpi` 40 test đạt, `init.sh` đạt. Chưa deploy staging/production.

### 2026-12-28 — Thêm nút xóa từng dòng KPI trên lưới nhập ngày

- Odoo 19 chỉ hiện nút thùng rác theo dòng cho list x2many; màn “Nhập KPI” là list độc lập nên trước đây không có nút xóa dòng (đoạn JS cũ chỉ trang trí `.o_list_record_remove` không hề tồn tại).
- Thêm widget `kpi_row_delete` (nút Xóa ở cột cuối mỗi dòng đã lưu): gọi `unlink` qua ORM rồi reload danh sách tại chỗ, giữ hộp thoại ngày đang mở để nhập lại dòng khác. Quyền xóa và khóa kỳ vẫn do `hr.kpi.daily.line.unlink` kiểm soát.
- Thêm trường ảo `delete_button` trên `hr.kpi.daily.line`; chỉ view nhập có nút xóa, view read-only không có.
- Test local: `./scripts/local-verify.sh hr_attendance_kpi` 39 test đạt; `./init.sh` đạt. Chưa deploy staging/production.

### 2026-12-28 — Giữ nhân viên đã lưu trữ trên bảng công và phụ cấp theo kỳ có dữ liệu

- Nguyên nhân: `hr.attendance.timesheet.wizard._prepare_timesheet` tìm danh sách chính thức bằng `hr.employee.search` mặc định `active_test=True`, nên nhân viên đã lưu trữ bị loại khỏi danh sách bãi; nếu còn giờ trong kỳ thì bị rơi sang mục “Đến hỗ trợ” với thông tin bãi sai, nếu không có giờ thì biến mất khỏi bảng công.
- Sửa: tìm cả nhân viên lưu trữ (`active_test=False`) nhưng chỉ giữ người lưu trữ có chấm công hoặc phụ cấp tháng trong kỳ; nhân viên đang hoạt động vẫn giữ nguyên. Nhân viên lưu trữ thuộc bãi ở lại đúng mục Ca Ngày/Ca Đêm/Cơ động, không bị chuyển sang “Đến hỗ trợ”.
- Phụ cấp: nhân viên lưu trữ có ca trong ngày vẫn lưu được phụ cấp ngày, nhận mặc định bãi khi áp dụng, và lưu được phụ cấp tháng nếu thuộc cây phòng ban của bãi.
- Kiểm tra production (chỉ đọc): có 22 nhân viên đã lưu trữ có chấm công trong tháng 12/2026, xác nhận lỗi ảnh hưởng dữ liệu thật.
- Test local: `./scripts/local-verify.sh hr_attendance_portal` (TestAttendanceTimesheet + TestDailyAllowance) 43 đạt; thêm test hồi quy cho nhân viên lưu trữ có ca, không ca, hỗ trợ bãi khác, phụ cấp ngày/tháng. Chưa deploy staging/production.

### 2026-12-26 — Sửa nhập vùng chấm công, chặn chốt công trùng ca, xử lý ca mở ẩn và timeout OCR CCCD

- Nhập vùng chấm công: sửa lỗi `AttributeError: 'list' object has no attribute 'strip'` khi CSV do Excel lưu có WKT không bọc ngoặc kép; tự bọc WKT có dấu phẩy, báo lỗi dòng rõ ràng nếu thừa cột, hỗ trợ thêm tệp Excel `.xlsx` (`openpyxl`). Cập nhật nhãn/hướng dẫn và vi.po.
- Chốt công ngoài: kiểm tra trước ca đang mở hoặc ca đã có trùng giờ, báo lỗi rõ bằng `UserError` thay vì để lỗi ràng buộc `hr.attendance`, tránh tạo ca đã đóng mới che ca mở cũ.
- Cổng chấm công: xác định trạng thái vào/ra theo ca đang mở thực tế thay vì chỉ `attendance_state`; ca mở ẩn sau ca đã đóng trả về lỗi xử lý gọn (`already_checked_in` / `attendance_conflict`), không ném lỗi JSON-RPC.
- Cron `flag missing checkout`: chỉ phân loại ca có trạng thái cần đổi; `_apply_session_vals` bỏ qua các field không đổi, giảm ghi đè tranh chấp (lỗi serialize khi chấm công đồng thời).
- OCR CCCD: giới hạn thời gian mỗi lượt Tesseract và tổng thời gian mỗi mặt (12s/lượt, 35s/mặt), giảm ảnh 2400px và ưu tiên PSM 6 để tránh worker timeout 120s khi bấm Nhập hồ sơ bằng CCCD.
- Test local: `./scripts/local-verify.sh hr_attendance_portal` 284 đạt (1 skip), `hr_attendance_offsystem` 21 đạt, `hr_employee_kv` 40 đạt (2 skip); `check-i18n-vi`, `check-doc-drift`, `check-module-map`, `check-test-imports` đều đạt. Chưa deploy staging/production; chưa chạy `agent-verify.sh` trên server công ty.

### 2026-12-24 — Chạy test trên máy cá nhân, sửa trạng thái và tài liệu

- `scripts/local-verify.sh`: một container có Odoo 19 và PostgreSQL, DB mẫu được giữ lại, tự dọn khi xong, khi lỗi và khi bị kill.
- Mặc định cài đủ mọi module như production, có tiếng Việt và font. Cả 10 module đều xanh trên máy cá nhân: 551 test, khoảng 5 phút (gồm 28 test bridge và 14 test IP công cộng ở hai PR cùng ngày).
- Sửa một số test dựa vào dữ liệu cũ hoặc tạo nhân viên không có mã. Không đổi code sản phẩm ngoài menu ở dưới.
- `hr_attendance_portal` 19.0.1.3.65 cài được trên DB trắng: tạo menu ẩn cũ nếu chưa có, menu đã có thì không đổi.
- `feature_list.json` chỉ còn việc đang mở. Bỏ quy tắc chỉ một việc `in_progress`, vì nhiều worktree làm song song.

### 2026-12-23 — 5 test cũ của bridge hết đỏ; xóa được chốt công ngoài có ảnh (`hr_attendance_offsystem` 19.0.1.1.1)

- Bốn test sai ở chính test: đọc ca bằng superuser, `assertRaises` hoàn tác việc hết hạn, kiểm tra một recordset luôn rỗng, và chờ 10 giờ công khi 2 giờ tăng ca chưa duyệt.
- Test thứ năm chỉ ra lỗi thật: xóa một chốt công ngoài có ảnh luôn báo lỗi vì ảnh bị xóa hai lần. Đã sửa.
- Chủ dự án quyết định: phải có quyền Chấm công mới xóa được chốt công ngoài. Người chỉ có quyền Nhân sự bị từ chối với thông báo rõ ràng.
- Test runtime trên Docker local (image `odoo:19`, DB trắng). Chưa chạy `agent-verify.sh` trên server công ty; bắt buộc trước khi deploy.

### 2026-12-23 — Hàng chờ theo bãi trả đủ mọi ca (`hr_attendance_bridge` 19.0.1.12.0)

- Chatbot chỉ liệt kê được 9 trong hơn 24 người đang làm ở một bãi. `GET /attendance/yard-queue` mặc định trả 25 dòng, tối đa 50 và không có cách đọc tiếp. Nay tối đa 200 dòng, có `offset` và `next_offset`. Mặc định vẫn 25 dòng.
- Thêm `filter=working`: đã chấm vào và chưa chấm ra, gồm ca đêm vào từ hôm qua (24 giờ gần nhất). Không đổi quyền, không đổi schema.
- Test runtime trên Docker local (image `odoo:19`, DB trắng): 81 test, 5 test mới đều đạt; 5 test cũ lỗi giống hệt trên `19.0-upgrade` chưa sửa. 200 dòng mất khoảng 0,1 giây. Chưa chạy `agent-verify.sh` trên server công ty; bắt buộc trước khi deploy. Deploy trước odoo-agent.

### 2026-12-23 — Bridge tắt JIT của PostgreSQL cho từng request (`hr_attendance_bridge` 19.0.1.11.1)

- Trên staging, tra một nhân viên bằng tài khoản đội trưởng mất khoảng 4,8 giây với 19/27 đội trưởng, odoo-agent chỉ chờ 5 giây nên báo «Odoo đang chậm». Gần hết thời gian là PostgreSQL biên dịch (JIT) câu lệnh của record rule; tắt JIT còn 0,03 giây, cùng số dòng.
- `SET LOCAL jit = off` trong `_auth`, chỉ có hiệu lực trong transaction của request. Không đổi quyền, không đổi schema.
- File bảng công xuất qua bridge dùng ngôn ngữ của user. Trước đó tiêu đề ghi ngày kiểu Mỹ (`12/01/2026` thay cho `01/12/2026`).

### 2026-12-23 — Đọc ca theo khoảng ngày cho báo cáo đi trễ, về sớm (`hr_attendance_bridge` 19.0.1.11.0)

- Thêm `GET /attendance/punch-range`, chỉ đọc, không đổi schema. Chi tiết ở `docs/ARCHITECTURE.md`.
- Test runtime trên Docker local (image `odoo:19`): 13 test mới đều đạt; 5 test cũ của module lỗi giống hệt trên `19.0-upgrade` chưa sửa. Chưa chạy `agent-verify.sh` trên server công ty; bắt buộc trước khi deploy.
