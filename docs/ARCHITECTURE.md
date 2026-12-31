# Kiến trúc — Odoo 19 Kiến Việt (custom HR)

Cập nhật ngày 09/12/2026 trên nhánh `19.0-upgrade`, DB test `odoo_19_test` (77 module `installed`). Chỉ mô tả code và dữ liệu đã kiểm trên stack test, không mô tả production.

## Bố cục repo

- Gốc `KV-odoo` là cây Odoo 19 đầy đủ (`odoo/`, `addons/`) cộng phần custom.
- Agent **chỉ sửa** `custom/`, `scripts/`, và file harness ở gốc (`AGENTS.md`, `docs/`, `init.sh`, `feature_list.json`, `PROGRESS.md`, `.cursor/rules/`).
- Không sửa core `odoo/` hay `addons/`.
- Script nâng cấp rehearsal (không thuộc repo harness): `/home/debian1/kv-odoo-19-upgrade/scripts/` (gồm `q.sh`, bản `xpath_check.py` cũ, `rehearsal-resanitize.sql`).
- Compose test: `/home/debian1/kv-odoo-19-upgrade/docker-compose.yml`, project `kv-odoo-19-test`, mount `/home/debian1/kv-odoo-releases/runtime` vào `/opt/odoo-release`; addons path trỏ `envs/staging/current/custom`.

## Các module custom

### `hr_attendance_portal`

Cổng chấm công `/attendance` (mã NV + PIN, không cần tài khoản Odoo), GPS/WiFi (IP công cộng), ảnh chấm công, kiosk dùng chung, workplaces, audit. Ghi `hr.attendance` sau khi kiểm PIN/session.

- Nhóm riêng: `hr_attendance_portal.group_hr_attendance_site_captain` (EN: Department Captain, VI: **Đội trưởng bộ phận**). Chỉ đọc nhân viên/chấm công trong phòng được ủy quyền, không tạo/sửa/xóa.
- Rà soát screen replay (chỉ `base.group_system`): `hr.attendance.face.review.batch` / `.line` quét ảnh `hr.attendance.event.face_image` bằng YuNet (detect/crop) + MiniFASNetV2 (passive 2D PAD), chạy cron từng khúc, không sửa event/attendance. Không phải xác minh danh tính hay 3D; kết quả chỉ để admin xem lại.
- Camera portal (personal_web): preview hiển thị center-crop zoom ~1.25x (không vẽ khung hướng dẫn), nhưng ảnh gửi lên luôn là full-frame từ video (rộng hơn preview, JPEG ≤ 280 KB, cạnh dài tối đa 768). Server chặn `face_too_close` nếu box mặt quá rộng/cao hoặc quá sát mép ảnh (recapture, event `rejected` vẫn lưu ảnh); ảnh punch photo trên admin dùng `object-fit: contain` để thấy đủ bối cảnh.
- Test: `custom/hr_attendance_portal/tests/`. File `test_*.py` phải được import trong `custom/<module>/tests/__init__.py`, nếu không Odoo bỏ qua; `scripts/check-test-imports.py` kiểm việc này cho mọi module.
- README hiện có (`custom/hr_attendance_portal/README.md`) vẫn mở đầu bằng "Odoo 18"; module trên nhánh này đã port lên 19 (`cd8608e4b13` và các commit sau).

### `hr_employee_kv`

Mở rộng nhân viên: mã NV, ảnh CCCD, nút **Tự nhập thông tin** (ưu tiên QR, fallback OCR; không tự chạy lúc upload), badge, giấy giới thiệu, ẩn menu Thảo luận/Lịch, override tiếng Việt (tab **Hợp đồng & Lương**).

- Model/parser: `custom/hr_employee_kv/models/models.py`, `custom/hr_employee_kv/models/id_card_qr.py`, `custom/hr_employee_kv/models/id_card_ocr.py`. Parser được phép trả khóa dict nội bộ `gender`; `_id_card_fields()` map sang `sex` trước khi ghi `hr.employee`.
- Views: `custom/hr_employee_kv/views/hr_employee_views.xml`, `custom/hr_employee_kv/views/hide_unused_menus.xml`, OWL widget `custom/hr_employee_kv/static/src/id_card_autofill.js`.
- Test: `custom/hr_employee_kv/tests/`.

### `hr_department_access`

Thêm `res.users.hr_authorized_department_ids` (chỉ Settings / `base.group_system` sửa được). Khi danh sách không rỗng, Python AND thêm domain vào `ir.rule._compute_domain` cho `hr.employee`, `hr.attendance`, `hr.version`, ... để quyền Administrator không OR phá hạn chế. Danh sách rỗng = truy cập toàn công ty.

- Test: `custom/hr_department_access/tests/test_department_access.py`.

### `kv_hr_contract`

Đánh số hợp đồng `HD.YYYY.NNN` trên `hr.version` (Odoo 19 đã gộp `hr.contract` vào `hr.version`). Đổi lương / tạo version cùng hợp đồng giữ số cũ; gia hạn (đổi `contract_date_start`) cấp số mới. PDF: route `/contracts/pdf/<int:contract_id>` (`auth="user"`).

- Test: `custom/kv_hr_contract/tests/` (số HĐ, quyền, menu, bố cục form). Bản shell rollback ngoài repo không hard-code số thứ tự phụ thuộc dữ liệu DB tay.

### Module bổ sung (đã cài trên cả `odoo_19_test` và `odoo_19`)

- `hr_attendance_kpi` — KPI chấm công theo bãi: nhập liệu ngày, tổng hợp tháng, HR khoá.
- `hr_attendance_offsystem` — chốt công ngoài hệ thống của Đội trưởng bộ phận và xuất BM02.
- `kv_locale` — định dạng ngày kiểu Việt (`dd/MM/yyyy`) cho web client.
- `web_responsive` — giao diện web responsive (OCA), phụ thuộc `web`, `web_tour`, `mail`.

### `hr_attendance_chatbot`

Khung chat nổi (OWL) trong backend. Chỉ user có nhóm `hr_attendance_chatbot.group_web_chat` **và** là nhân sự chấm công (`hr_attendance.group_hr_attendance_officer`) hoặc Đội trưởng bộ phận mới dùng được. Module không tự gọi model AI: server Odoo gửi tin nhắn cùng `odoo_uid` tới kbs-ai-platform (`/api/v1/platform/channels/odoo-web/invoke`), Platform chuyển cho odoo-agent, và odoo-agent đọc, ghi Odoo qua `hr_attendance_bridge`. URL và secret của kênh lấy từ biến môi trường hoặc `ir.config_parameter`; trình duyệt không thấy secret. Chưa cấu hình thì khung chat ẩn.

- Model: `hr.attendance.chat.message` (hiện 40 dòng gần nhất; cron `_cron_maintenance` xoá theo `retention_days`) và `hr.attendance.chat.proposal` (bản hiển thị của đề xuất ở Platform, hạn 30 phút). ACL chỉ đọc cho người dùng; mọi ghi qua method server có kiểm tra chủ sở hữu. User bấm **Xác nhận** thì việc ghi mới chạy.
- Route JSON-RPC: `/attendance_chatbot/{status,history,clear,message,confirm,dismiss}` (`type="jsonrpc"`, `auth="user"`). Test: `custom/hr_attendance_chatbot/tests/`.
- Widget hiển thị câu trả lời trợ lý bằng Markdown an toàn: escape HTML trước, rồi mới dựng đậm, danh sách (`-`, `*`, `•`, `–`), bảng và liên kết `http`/`https`. Tin của người dùng vẫn là text thuần. Test: `custom/hr_attendance_chatbot/static/tests/markdown.test.mjs`.

### `hr_attendance_bridge`

HTTP JSON bridge cho tiến trình ngoài `odoo-agent` (không phải chatbot, không gọi model AI). Route nhận Bearer HS256 JWT, kiểm hạn/`aud`/`sub`/`odoo_uid`, rồi chạy `with_user(odoo_uid)`; không dùng session cookie làm quyền. Secret lấy từ `ODOO_AGENT_TOKEN_SECRET` hoặc `ir.config_parameter` `hr_attendance_bridge.jwt_secret`. `GET /whoami` trả hồ sơ của chính user trong token: `odoo_uid`, `name`, `emp_code`, `job`, `login`, `email`, `roles`, `yards`, `yards_unrestricted`, `can_read_contracts`, `can_read_kpi`; `login`/`email` là hai field additive để admin console Platform gắn nhãn người thật cho danh tính Odoo (chuỗi rỗng nếu chưa đặt), không đổi xác thực hay logic quyền.

`POST /platform/users/lookup` là route duy nhất không chạy theo một user Odoo: admin console Platform dùng nó để tìm user Odoo khi gắn danh tính. Token ký cùng secret nhưng phải có `iss=platform`, `aud=odoo-bridge`, `scope=odoo.users.lookup` và hạn tối đa 60 giây (+5 giây lệch giờ); token `aud=odoo-agent` của user bị 401 ở đây, và token này bị 401 ở mọi route khác. Body `{q?, limit?}` (tối đa 50, tìm không dấu theo tên/login/email) hoặc `{odoo_uid}`. Trả `{users:[{odoo_uid,name,login,email}], has_more}`, chỉ user nội bộ đang hoạt động; không trả user portal, user đã lưu trữ hay OdooBot. Chỉ đọc.

- Route: `GET /whoami`; `GET /attendance/{units,shifts,shift-detail,yard-queue,punch-range,timesheet,timesheet-export,offsystem-closes,allowances}`; `GET /employees`, `GET /kpi/sheet`, `GET /contracts`; `POST /attendance/proposals`, `POST /attendance/proposals/{id}/{claim,execute,dismiss}`. `GET /attendance/punch-range?date_from=&date_to=&yard=|emp_code=|name=` trả mọi ca của một bãi hoặc một người trong tối đa 63 ngày (giờ Việt Nam, cờ ca hỗ trợ, nguồn giờ ra), để agent tính đi trễ, về sớm; Odoo không có giờ bắt đầu ca nên route không tự kết luận trễ hay sớm. Record rule của user quyết định ca nào được thấy; `on_roster` chỉ đúng khi user thấy đủ mọi ca của người đó. `GET /attendance/yard-queue` đọc ca theo bãi và ngày (`needs_action`, `missing_checkout`, `overtime_pending`, `working`, `all`), mặc định 25 và tối đa 200 dòng một lần, đọc tiếp bằng `offset`/`next_offset`, vẫn theo quyền của user. `GET /attendance/timesheet-export?yard=&date_from=&date_to=` tạo wizard theo user trong token, gọi đúng `action_export()` và `_render_xlsx()` như nút «Xuất bảng công», trả `{file:{file_name,mime_type,content_base64,size},timesheet}` (tối đa 62 ngày, cùng kiểm tra quyền bãi).
- Bãi và phòng ban (`yard`) là một: `custom/hr_attendance_bridge/models/attendance_bridge_units.py` tìm theo tên mọi ngôn ngữ, tên nơi làm việc, viết tắt, không dấu, chỉ trong các đơn vị user được xem (record rule `hr.department`, hoặc phòng được ủy quyền của đội trưởng). Trùng tên thì ưu tiên phòng của nhân viên; khi đọc thì bỏ đơn vị chưa từng có ca và báo trong `unit.skipped_without_shifts`, khi ghi chốt công ngoài, phụ cấp, KPI, hợp đồng thì không bỏ mà hỏi; còn nhiều đơn vị thì trả 400 `unit_ambiguous` kèm `options`, không tự chọn. `GET /attendance/units` trả danh sách, có `q` thì trả đơn vị khớp.
- Ghi vào một ca: `attendance_id`, `shift_start`, `shift_end` chọn đúng một ca của nhân viên trong ngày; còn nhiều ca thì 400 `shift_ambiguous`. Đề xuất lưu giờ vào/ra lúc lập; lúc xác nhận kiểm lại quyền và giờ, ca đã đổi giờ thì từ chối.
- Đọc chấm công theo tên hoặc `emp_code`, ngày Việt Nam, bãi; bảng công lấy sáu mục thật của `hr.attendance.timesheet.wizard`; chốt công ngoài từ `hr.attendance.offsystem.close`; phụ cấp ngày từ `hr.attendance.daily.allowance`.
- Phase 6: `GET /employees` trả tên/mã/bãi/chức vụ trong record rule; `GET /kpi/sheet` trả bảng `hr.kpi.monthly.sheet` cùng dòng ngày (không xuất Excel); `GET /contracts` trả số HĐ/ngày/loại từ `hr.version` (không PDF). Ghi KPI qua `hr.kpi.daily.entry`/`hr.kpi.monthly.sheet.action_hr_lock`, ghi hợp đồng qua `action_kv_assign_contract_number`/`action_kv_remove_contract`.
- `GET /attendance/yard-queue`: `needs_action` và `missing_checkout` chỉ tính một ca chưa có giờ ra khi ca đã mở quá số giờ `attendance_missing_checkout_hours` của công ty, tính từ giờ vào của chính ca đó. Giới hạn được tính lúc hỏi bằng `hr.attendance._checkout_overdue()`, cùng hàm với job gắn `missing_checkout` mỗi giờ, nên không phải chờ job; `missing_checkout` và `exception_code` của từng dòng cũng theo đó, và `missing_checkout` luôn sai với ca đã từ chối hoặc đã đóng. Người đang làm việc nằm ở `working`. `date` là ngày bắt đầu ca. Thêm `include_previous_day=1` (chỉ với `needs_action`, `missing_checkout`, `overtime_pending`) để lấy cả ca bắt đầu ngày hôm trước, mỗi dòng giữ `work_date` của mình.
- `POST /attendance/proposals/check` nhận `{action_type, arguments}` như khi tạo đề xuất (có thể thiếu `reason`, `note`), ghi thử bằng đúng hàm ghi thật rồi hoàn tác, trả `{action_type, ok, items: [{name, emp_code, ok, code, message, hr_can_do, reason_required}]}`. Các mục của một batch được thử lần lượt như khi ghi thật. `reason_required: true` nghĩa là Odoo sẽ nhận nếu có thêm lý do. Mã riêng: `employee_not_found`, `employee_not_in_yard`, `open_shift`, `overlapping_shift`, `overlapping_denied_shift`, `overlapping_zero_hour_shift`, `shift_not_found`, `closed`, `denied`, `other_yard`, `outside_edit_window`, `no_permission`, `hr_only`, `not_denied`, `not_own_denial`, `overtime_would_decrease`; mọi từ chối khác của Odoo là `invalid_input` hoặc `forbidden` kèm câu báo của Odoo. Quá 30 mục thì không thử: mọi mục trả `ok: false`, `code: "not_checked"`. Ảnh minh chứng không kiểm ở đây: gửi `evidence` thì trả 400.
- Chỉ nhân sự: `GET /employees` với `include_former=1` (người đã nghỉ, `status` `working`/`left`), `GET /employees/birthdays` (`month` hoặc `date_from`+`date_to`; quyền `hr.group_hr_user`), `GET /contracts/ending` (`date` hoặc `date_from`+`date_to`; quyền như `/contracts`). Hai danh sách sau có `yard` (bãi hoặc phòng ban, không cần quyền chấm công, trong phạm vi phòng ban của user), `include_former`, `limit` (tối đa 200), `offset`, và trả `total`, `truncated`, `next_offset`. Mỗi người chỉ tính hợp đồng có ngày bắt đầu mới nhất.
- Ghi qua 14 `action_type` (danh sách thật: `ACTION_METHODS` trong `custom/hr_attendance_bridge/models/attendance_bridge.py`). KPI và hợp đồng: `kpi.score_set`, `kpi.lock`, `contract.assign_number`, `contract.remove`. Chấm công: `attendance.set_recognized_hours`, `attendance.captain_overtime`, `attendance.hr_overtime`, `attendance.deny`, `attendance.undo_deny`, `attendance.restore`, `attendance.confirm_checkout`, `attendance.correct_boundary`, `attendance.offsystem_close`, `attendance.allowance_set`; method thật là `action_set_recognized_hours`, `action_captain_overtime`, `action_hr_overtime`, `action_deny_session`, `action_undo_deny_session`, `action_restore_session`, `action_confirm_checkout`, `hr.attendance.correction.submit_for`, tạo `hr.attendance.offsystem.close`, và tạo/cập nhật `hr.attendance.daily.allowance`. Alias cũ `attendance.reduce_regular` / `action_reduce_regular` vẫn được nhận và chuẩn hóa khi tạo/claim/execute proposal (kể cả proposal đã lưu trước đây).
- Ảnh minh chứng cho `attendance.offsystem_close`: `POST /attendance/proposals` nhận thêm top-level `evidence` (chỉ cho `attendance.offsystem_close`, không đặt trong `arguments_json`, không dùng cho batch/`items` hay action khác). `evidence` là mảng 1–3 phần tử `{file_name?, mime_type, content_base64}`: `mime_type` chỉ `image/jpeg|image/png|image/webp`, base64 chuẩn, magic bytes phải khớp MIME, mỗi ảnh giải mã 1 byte–5 MiB; tổng body tối đa 21 MiB (`413 payload_too_large`). `file_name` chỉ là metadata an toàn (nếu có), tên lưu luôn sinh `evidence-<n>.<jpg|png|webp>`. `arguments` có thể kèm `evidence_note` (text tối đa 2000 ký tự). Bridge tạo `ir.attachment` (`public=False`, gắn `hr.attendance.bridge.proposal`) bằng đúng user trong token; `arguments_json` chỉ lưu `evidence_note`/`evidence_count` (không base64). Response tạo proposal có thêm `evidence_count`. Khi execute, ảnh được gắn sang `hr.attendance.offsystem.close` cùng `evidence_note`; khi dismiss/hết hạn, cron dọn ảnh của proposal hết hạn (sau 5 phút dung sai) hoặc ảnh mồ côi; khi HR xóa close thì xóa ảnh kèm. `GET /attendance/offsystem-closes` trả thêm metadata `evidence_note`, `attachment_count`, `attachment_names` (không bytes/base64). Lỗi evidence trả `{error:"invalid_input", message}` status 400 và không tạo proposal/attachment nào. BM02 cột minh chứng ghi `evidence_note` + «N ảnh minh chứng: tên...» (ảnh thủ công vẫn ghi «Có file đính kèm»).

## Nhóm quyền thật (đã đối chiếu XML + DB test)

| Vai trò thường gọi | XMLID / ghi chú | Tên EN | Tên VI trên DB test |
| --- | --- | --- | --- |
| Người dùng nội bộ | `base.group_user` | Internal User | Người dùng Nội bộ |
| Quyền truy cập | `base.group_erp_manager` | Access Rights | Quyền truy cập |
| Admin / Cài đặt | `base.group_system` | Role / Administrator | Cài đặt |
| Nhân sự (Officer) | `hr.group_hr_user` | Officer: Manage all employees | Chuyên viên: Quản lý toàn bộ nhân viên |
| Quản trị HR | `hr.group_hr_manager` | Administrator | Quản trị viên |
| Đội trưởng bộ phận | `hr_attendance_portal.group_hr_attendance_site_captain` | Department Captain | Đội trưởng bộ phận |
| AI Read Only | **Không có xmlid** trong `ir_model_data`. Có trong DB test (id 116), comment "Read-only access for AI assistant". | AI Read Only | (chưa dịch) |
| Chấm công — đọc của mình | `hr_attendance.group_hr_attendance_own_reader` | User: Read his own attendances | Người dùng: Đọc chấm công của chính mình |
| Chấm công — officer | `hr_attendance.group_hr_attendance_officer` | Officer: Manage attendances | Người phụ trách: Quản lý chấm công |
| Ngày nghỉ — officer | `hr_holidays.group_hr_holidays_user` | Officer: Manage all requests | Người phụ trách: Quản lý tất cả đơn |

Lưu ý: hội thoại đôi lúc gọi "Đội trưởng bãi". Tên trên hệ thống là **Đội trưởng bộ phận**. Không bịa xmlid cho nhóm AI Read Only.

## Stack đã cài (77 module, chỉ HR)

Đã gỡ `project`, `project_todo`, `hr_timesheet`, `account`, `stock`, `spreadsheet_dashboard`, `l10n_vn`, ... Menu gốc Thảo luận (`mail`) và Lịch (`calendar`) **ẩn bằng view** trong `hr_employee_kv` (không gỡ được: `mail` là nền, `calendar` là dependency của `hr_holidays`).

Menu chính hiện còn: Liên hệ, Nhân viên, Chấm công, Ngày nghỉ, Ứng dụng, Cài đặt.

Một số module phụ vẫn installed vì bị kéo theo HR (ví dụ `payment`, `product`, `sales_team`, `sms`, `spreadsheet`) — không phải app người dùng đang xài. Khi inherit view, kiểm XPath trên đúng 77 module này, không giả định `account` / `stock` / `project` / `hr_timesheet` còn tồn tại.

## Ranh giới

Xem `docs/SAFETY.md`. Nền: `./init.sh`. Test trên máy cá nhân: `./scripts/local-verify.sh <module>`. Kiểm chứng đầy đủ trên DB tạm ở server: `./scripts/agent-verify.sh <module>`.
