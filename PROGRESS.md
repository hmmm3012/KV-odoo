# PROGRESS.md — Kiến Việt Odoo 19 harness

Nhật ký tiến độ giữa các phiên. Đây là nguồn sự thật cùng `feature_list.json`, không lấy trạng thái từ đoạn chat.

## Trạng thái hiện tại

- Nhánh: `19.0-upgrade` (push lên `origin` — `hmmm3012/KV-odoo`)
- Việc đang mở (`in_progress`, WIP=1): không có
- Việc tiếp theo: portal .58 (zoom preview + full-frame capture + `face_too_close`) mới lên **staging** release `20261215-040452-82af57de729c`; cần test thiết bị + calibration ngưỡng framing trước khi promote production. Rà soát screen replay đã lên cả staging và production (portal .57), còn calibration ảnh thật để chốt ngưỡng PAD.

## Nhật ký phiên

### 2026-12-23 — 5 test cũ của bridge hết đỏ; xóa được chốt công ngoài có ảnh (`hr_attendance_offsystem` 19.0.1.1.1)

- Bốn test sai ở chính test: đọc ca bằng superuser, `assertRaises` hoàn tác việc hết hạn, kiểm tra một recordset luôn rỗng, và chờ 10 giờ công khi 2 giờ tăng ca chưa duyệt.
- Test thứ năm chỉ ra lỗi thật: xóa một chốt công ngoài có ảnh luôn báo lỗi vì ảnh bị xóa hai lần. Đã sửa.
- Còn mở, cần chủ dự án quyết định: người chỉ có quyền Nhân sự (không có quyền quản trị Chấm công) vẫn bị từ chối khi xóa chốt công ngoài, vì `unlink` đọc ca bằng quyền của họ.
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

### 2026-12-22 — Tìm user Odoo cho admin console Platform (`hr_attendance_bridge` 19.0.1.9.0)

- Thêm `POST /platform/users/lookup` (token riêng `aud=odoo-bridge`, `scope=odoo.users.lookup`), chỉ trả user nội bộ đang hoạt động. Chi tiết ở `docs/ARCHITECTURE.md`.
- Chạy test runtime trên Docker local (image `odoo:19`, DB trắng): 39 test, 10 test mới đều đạt; 5 test cũ lỗi giống hệt trên `19.0-upgrade` chưa sửa. DB trắng phải bỏ record `menu_hr_overtime_to_approve` của `hr_attendance_portal` mới cài được. Chưa chạy `agent-verify.sh` trên server công ty; bắt buộc trước khi deploy.

### 2026-12-22 — PR chỉ còn check tĩnh

- Job `odoo-tests` (self-hosted) rời khỏi PR và push, chuyển sang `.github/workflows/odoo19-runtime.yml` chạy tay. Chưa có runner nên job này chỉ xếp hàng 24 giờ rồi bị hủy; câu «CI self-hosted chạy đủ» trong các mục cũ không còn đúng.
- Thay cho job đó: bắt buộc chạy `./scripts/agent-verify.sh` trên server công ty trước mọi lần deploy (`AGENTS.md`, `docs/RELEASES.md`, `docs/SAFETY.md`).

### 2026-12-21 — Xuất bảng công giống nút web (`hr_attendance_bridge` 19.0.1.6.0)

- Thêm `GET /attendance/timesheet-export`: tạo `hr.attendance.timesheet.wizard` theo user trong token, gọi `action_export()` rồi `_render_xlsx()` và `_filename()` (đúng code nút «Xuất bảng công» và controller `/hr_attendance_portal/timesheet/<id>`), trả file base64 + metadata + sáu mục bảng công. Không tự dựng lại workbook; kiểm tra quyền bãi/ngày/62 ngày do wizard lo.
- Manifest `19.0.1.5.1` → `19.0.1.6.0`. Test `custom/hr_attendance_bridge/tests/test_timesheet_export.py`: so khớp workbook/file name với `_render_xlsx()`/`_filename()` của wizard, tháng đủ dùng `BCC T9.2026 ...`, captain bị 403 ở bãi khác, khoảng đảo/quá 62 ngày bị 400, officer xuất được mọi bãi.
- Feature `bridge-timesheet-export` để `not_started` vì `attendance-chatbot-19` đang `in_progress`. Kiểm chứng local: ruff, compileall, invariants, i18n PASS; `--skip-runtime` chỉ thiếu xpath_check vì sparse checkout không có Odoo source/đủ module (CI self-hosted chạy đủ). Không deploy staging/production.
- So sánh staging read-only (AEONBT 14/12–20/12/2026): file qua agent `exportAttendanceTimesheet` (proxy gọi đúng wizard method trên staging, rollback transaction) và file nút web cùng `action_export()`/`_render_xlsx()`: `xl/worksheets/sheet1.xml`, `xl/styles.xml`, `sharedStrings.xml`, `workbook.xml` giống từng byte; chỉ `docProps/core.xml` khác timestamp tạo file (xlsxwriter ghi giờ hiện tại). File name web `BCC 14122026-20122026 AEONBT.xlsx` được agent đổi sang `BCC-14122026-20122026-AEONBT.xlsx` cho hợp đồng attachment ASCII; nội dung workbook giống hệt.

### 2026-12-21 — Lý do khóa ca rõ ràng + mã lý do trên bridge

- `hr.attendance.bridge._edit_block_details` tách `edit_block_code` (`closed`, `denied`, `outside_edit_window`, `other_yard`, `no_permission`, hoặc rỗng) và `edit_block_reason` tiếng Việt rõ ràng; bỏ câu «ngoài bãi hoặc cửa sổ sửa».
- Ca quá hạn sửa theo `attendance_captain_edit_days` (mặc định 3) trả «Đã quá hạn sửa (chỉ sửa được trong N ngày).»; ca khác bãi validating trả «Ca thuộc bãi khác, bạn không có quyền sửa.».
- Mọi payload `_serialize_attendance` (`/attendance/shifts`, `/attendance/shift-detail`, `/attendance/yard-queue`) thêm `edit_block_code`; `edit_block_reason` giữ nguyên để tương thích. Manifest `19.0.1.5.1`.
- Test thêm trong `custom/hr_attendance_bridge/tests/test_chat_feedback.py`. Feature `bridge-edit-block-reason` để `not_started` vì `attendance-chatbot-19` đang `in_progress`. Không deploy staging/production, không chạy Docker/Odoo runtime.

### 2026-12-21 — Phản hồi chat: quyền hợp đồng, markdown, đề xuất gộp

- `GET /whoami` thêm `can_read_contracts` và `can_read_kpi`. `GET /contracts` và action hợp đồng trả 403 nếu user không có quyền quản lý hợp đồng. `GET /kpi/sheet` trả 403 nếu không phải đội trưởng hoặc nhân sự.
- Đề xuất với `arguments.items` ghi từng ca và trả `results` từng dòng. Widget chỉ ghi một tin assistant mỗi lượt; các đề xuất còn lại hiện thẻ xác nhận, không lặp summary. Markdown tách danh sách chạy thành gạch đầu dòng, vẫn escape HTML.
- Feature `chat-feedback-four` để `not_started` vì `attendance-chatbot-19` đang `in_progress`. Không deploy staging/production.


### 2026-12-21 — Route đọc hàng chờ theo bãi (`hr_attendance_bridge` 19.0.1.4.0)

- Thêm `GET /attendance/yard-queue` chỉ đọc: ca theo bãi và ngày Việt Nam, lọc `needs_action` / `missing_checkout` / `overtime_pending` / `all`, tối đa 50 dòng, vẫn `with_user` và record rule.
- Hợp đồng: `plans/2026-12-21-yard-queue-bridge.md`. Feature `bridge-yard-queue` để `not_started` vì `attendance-chatbot-19` đang `in_progress`.
- Kiểm chứng local: `node custom/hr_attendance_chatbot/static/tests/markdown.test.mjs` → 19 pass. `./scripts/agent-verify.sh hr_attendance_bridge --skip-runtime` và `hr_attendance_chatbot --skip-runtime` → PASS. Stack `kv-odoo-19-test` không chạy trên máy này nên chưa chạy unit test Odoo. Không deploy staging/production.

### 2026-12-21 — Danh sách Markdown an toàn trên widget chat

- Widget đã render Markdown an toàn từ PR 116–119. Bổ sung danh sách gạch đầu dòng với `•`, `*`, và `–`, vẫn escape HTML trước khi dựng thẻ.
- Feature `chatbot-markdown-lists` để `not_started` vì `attendance-chatbot-19` đang `in_progress`.
- Kiểm chứng local: `node custom/hr_attendance_chatbot/static/tests/markdown.test.mjs`. Không deploy staging/production.



### 2026-12-16 — Port `hr_attendance_chatbot` sang Odoo 19 (local branch, chưa deploy)

- Tạo nhánh `cursor/attendance-chatbot-19` từ `19.0-upgrade`, copy module từ nhánh 18.0 `cursor/attendance-litellm-chatbot-684a` (chỉ `custom/hr_attendance_chatbot`).
- Port Odoo 19: manifest `19.0.1.0.0`; 5 route đổi `type="jsonrpc"`; xác nhận OWL/session_info/rpc tương thích.
- Đồng bộ semantics portal 19: preview/validate dùng `_check_session_decidable` (chặn bãi khác/ngoài hạn đội trưởng), `_round_worked_hours`, cho phép giờ công nhận > chuẩn/elapsed (tách phần dư thành tăng ca), tự chốt giờ ra khi thiếu checkout, kiểm tra hạn mức tăng ca `_cap_hours` và case `closed`; `review_queue` lọc `closed` + `captain_owns_validating_lot`; ngày làm việc theo `_local_day` (Asia/Ho_Chi_Minh).
- Sửa lỗi port: lịch sử lấy 40 dòng mới nhất (thay vì cũ nhất); ACL chat models chỉ đọc (chặn client sửa proposal/message), mọi ghi qua method server có kiểm tra chủ sở hữu; claim proposal nguyên tử (`pending -> processing` bằng SQL) chống double-confirm; confirm dùng savepoint để lỗi action không commit dở; validate tool args trả `error` thay vì 500; giới hạn timeout 60s/4 vòng; nhiều proposal trong một lượt đều được gắn vào transcript; cron `_cron_maintenance` hết hạn proposal + xoá lịch sử theo `retention_days` (mặc định 90); ẩn workplace nếu captain không được đọc location.
- Bổ sung `i18n/vi.po`, `tests/test_chatbot.py` + `tests/test_chatbot_http.py` (eligibility/config, search/detail/queue, reduce/overtime semantics, ACL tamper, expiry/dismiss/confirm-twice/savepoint, history 40, cron, LLM loop/malformed args/multi-proposal/timeout, JSON-RPC routes + session_info).
- Cập nhật `AGENTS.md`, `docs/ARCHITECTURE.md`, `feature_list.json` (`attendance-chatbot-19` đang `in_progress`), `plans/2026-12-16-attendance-chatbot-port.md`, `plans/README.md`.
- Kiểm chứng local (chưa deploy): cài `-i hr_attendance_chatbot` + test trên DB tạm từ template, mount local `custom` vào container: **34 test, 0 failed / 0 error**; `./scripts/agent-verify.sh hr_attendance_chatbot --skip-runtime` PASS; `./init.sh` OK (1 in_progress).
- Deploy staging (2026-12-16 15:02 ICT): commit `87a8a277b29` → release `20261216-143944-87a8a277b292` (`migration_risk=schema`, `release-deploy.sh staging --apply` + cài mới thủ công `-i hr_attendance_chatbot --no-http --stop-after-init </dev/null`, restart `kv-odoo-19-test-odoo-1`); DB `odoo_19_test` báo `hr_attendance_chatbot 19.0.1.0.0 installed`, 78 module, HTTP 8269 `/web/login` + `/attendance` 200, log 0 Traceback/ERROR.
- Fix i18n: `vi.po` đầu tiên thiếu `#: model/...` reference nên Odoo không map được translation; export chính thức bằng `odoo-bin i18n export -c /etc/odoo/odoo.conf -d odoo_19_test -l vi -o /tmp/hr_attendance_chatbot.po hr_attendance_chatbot`, điền đủ 93 msgstr, bump `19.0.1.0.1`, commit `96605b1928f` → release **`20261216-150209-96605b1928f3`** (`migration_risk=data`) deploy staging (`-u hr_attendance_chatbot --i18n-overwrite` 0.8s, restart chỉ staging odoo). DB translation đã có tiếng Việt (vd. `state` → `Trạng thái`); release staging hiện tại `20261216-150209-96605b1928f3`; previous `20261216-143944-87a8a277b292`; production vẫn `20261215-113850-4aa0d6770f49` (chưa promote).
- Refresh template `odoo_19_test_tpl` từ staging sau cài/update; `./scripts/agent-verify.sh hr_attendance_chatbot` trên artifact staging PASS (30 test / 34 stats, 0 failed / 0 error; ERROR lines 14 là noise `cursor already closed` lúc teardown HTTP test); `./scripts/e2e-smoke.sh` PASS; `./init.sh` OK (`check-template-freshness: OK (9 modules match odoo_19_test)`); `check-release-state.sh` OK.
- Chưa cấu hình LiteLLM cho staging: 3 ICP `hr_attendance_chatbot.litellm_*` đang trống nên widget ẩn (`enabled=false` cho mọi user) — staging container không gọi được host `127.0.0.1:14000` (LiteLLM chỉ bind loopback host, bridge 172.23.0.1 refused, ai-gateway network 172.21.0.0/16 bị Docker isolation). Cần chọn cách nối mạng (attach staging container/relay/network) + model + API key trước khi UAT thực tế.
- Chưa làm: cấu hình ICP + UAT staging với LiteLLM thật, rồi promote production (chờ user xác nhận prod + cửa sổ ngoài giờ chấm công; backup do release-deploy tự làm).

### 2026-12-15 — Camera portal zoom preview nhẹ, ảnh chấm công full-frame rộng hơn + chặn `face_too_close` (portal 19.0.1.3.58)

- Preview portal vẽ center-crop ~1.25x của video kèm khung hướng dẫn đặt khuôn mặt; ảnh chụp gửi lên vẫn là **full-frame** từ `<video>` (rộng hơn preview 1.25x mỗi chiều), xin luồng `1280×960` 4:3 ideal, chụp tối đa cạnh dài `768`, encode JPEG thích ứng quality 0.62/0.55/0.48 rồi fallback `512/0.62`, ngân sách ≤ 280 KB (dưới giới hạn server 300 KB). Preview canvas cap 720px; không dùng `track.applyConstraints({zoom})` và không crop ảnh chụp.
- Server `face_pipeline`: thêm `face_too_close` vào `QUALITY_RECAPTURE`; kiểm tra framing (YuNet box trên ảnh đã resize 512): width ratio ≤ 0.55, height ratio ≤ 0.70, cách mép ≥ 3% cạnh ngắn. Chỉ bật cho `_process_punch_face`/`preview_face` bằng `enforce_framing=True`; `process_face()` mặc định và đường enrollment không đổi. Punch bị reject `face_too_close` vẫn lưu `face_image` để hậu kiểm; thêm selection `face_too_close` + filter **Face Too Close** trong search event; message portal hướng dẫn lùi lại.
- Admin `punch_photo_field.css` đổi `object-fit: contain` để thấy đủ bối cảnh, không crop ảnh; ảnh event/attendance/face review giữ nguyên kích thước hiển thị.
- Test thêm framing (biên kích thước/mép/option/enrollment), `preview_face`, và punch thật (không mock `_process_punch_face`) bị reject `face_too_close`, event `rejected` lưu ảnh, không tạo `hr.attendance`. Cô lập `TestFaceReviewBatch` khỏi batch active có sẵn trong template DB (clone từ staging) bằng cancel trong transaction test.
- Version `19.0.1.3.57` → `19.0.1.3.58`; commits `bcbe04cb61a`, `82af57de729`; release `20261215-040452-82af57de729c` (migration_risk none) deploy **staging** (chưa promote production), `-u hr_attendance_portal`, HTTP `/web/login` + `/attendance` 200.
- Kiểm chứng: `./scripts/agent-verify.sh hr_attendance_portal` PASS **252 test, 0 failed / 0 error**; ruff/compile/XML/invariants/xpath PASS; `./scripts/e2e-smoke.sh` PASS. Template DB refresh từ staging .58.
- Chưa kiểm thử thực tế trên điện thoại/trình duyệt và chưa calibration ngưỡng framing/capture size trên ảnh thật; cần làm trước khi tin hoàn toàn hoặc promote production.

### 2026-12-15 — Rà soát ảnh chấm công bị chụp lại từ màn hình (portal 19.0.1.3.57)

- Mục tiêu chốt với admin: chỉ admin rà soát ảnh đã lưu để tìm dấu hiệu chụp lại màn hình; quét cả lượt `rejected`; dùng MiniFASNet (không SDK thương mại); không làm active liveness/3D, không đổi luồng chấm công.
- Thêm `hr.attendance.face.review.batch` / `.line` và menu **Face Review** dưới Chấm công, chỉ `base.group_system` (menu, ACL, record rule multi-company, method guard). Root menu Chấm công được mở thêm cho `base.group_system` để admin thuần cũng thấy menu.
- Pipeline rà soát: YuNet 2023mar detect/crop (ngưỡng audit score 0.70, cạnh nhỏ 20 px, rộng ≥ 3% ảnh) + **MiniFASNetV2 2.7_80x80** ONNX (`data/face_antispoof_minifasnetv2.onnx`, Apache-2.0, SHA256 `0cbe5caec95c31de9d2ef845cb85407d76aecd1b6a2c0e343f7d35306bfbccb8`, crop scale 2.7, input 80×80 BGR [0,255], lớp 0 giấy / 1 người thật / 2 màn hình). Không dùng SFace/model mask/đo sáng trong đường rà soát.
- Kết quả: `live`, `screen_replay_suspected`, `print_suspected`, `uncertain`; face outcome `single_face`, `no_face`, `multiple_faces`, `unreadable`, `no_photo`, `error`. Ảnh không copy; dòng kết quả đọc ảnh gốc qua `sudo()` sau ACL chỉ admin; có `checked`/`admin_note`, không sửa event/attendance.
- Chạy nền: cron `ir_cron_process_face_review` mỗi phút, tối đa `chunk_size=200` ảnh/lần, khóa `pg_try_advisory_xact_lock`, tự dừng 15:45–17:15 ICT (đổi qua system param), snapshot `max_event_id`, cursor `last_event_id`, unique `(batch_id,event_id)`, huỷ/chạy tiếp, một đợt active tại một thời điểm. Kết quả không nhúng vào form batch để tránh tải hàng chục nghìn dòng; mở qua nút **Open Results**.
- Test: thêm `tests/test_face_review.py` (helper detect/PAD, scope gồm rejected, cron/retry/cancel/quiet hours, ACL/menu cho admin thuần + internal/HR/attendance officer/captain, missing filestore). `./scripts/agent-verify.sh hr_attendance_portal` PASS: **246 test, 0 failed / 0 error**; ruff/compile/XML/invariants/xpath PASS.
- Fix .57: ảnh event thiếu file trong filestore (staging) không còn làm hỏng cả batch; đọc ảnh lỗi được ghi thành dòng `unreadable`/`error` và batch tiếp tục. Batch `FR/2026/0002` trên staging trước đó kẹt `queued` vì stack test đặt `ODOO_MAX_CRON_THREADS=0`; đã bật thành `1`, recreate container staging, batch chuyển `running`. Production có `max_cron_threads=1` và batch production cũng `running` (600+/15.862 ảnh tại thời điểm ghi). Staging chỉ có 478 file filestore cho 62k attachment nên phần lớn ảnh staging sẽ thành `no_photo`; dùng production để rà soát thật.
- Release `20261215-024037-99be5ed30b25` (git `99be5ed30b2`, migration_risk none) deploy staging và production; `-u hr_attendance_portal` thành công, chỉ restart container Odoo của từng môi trường. Prod backup `/home/debian1/kv-odoo-releases/backups/odoo_19-pre-20261215-024037-99be5ed30b25-20261215_024851.dump`.
- Smoke production: local `/web/login` + `/attendance` 200, public `https://hrmkienviet.ddns.net/web/login` 200; DB `odoo_19` báo 19.0.1.3.57; menu **Face Review** có group `Role / Administrator`; cron `Attendance: process face review batches` active mỗi 1 phút; `SHOW jit` = off; log sau restart 0 Traceback/CRITICAL/ERROR.
- Template `odoo_19_test_tpl` refreshed từ staging .57; `./init.sh` PASS (ruff/compile/xpath/invariants/i18n/doc-drift/module-map/feature-state/secrets/template freshness/HTTP/release pointers). `e2e-smoke.sh` PASS.
- Chưa calibration trên ảnh thật: ngưỡng mặc định live 0.80 / screen 0.50 / print 0.50 chỉ là khởi đầu; cần chạy mẫu người thật + ảnh chụp màn hình và chốt ngưỡng trước khi tin kết quả.

### 2026-12-14 — Ca cần xử lý ẩn ca đã chốt (portal 19.0.1.3.55)

- "Ca cần xử lý" (`action_site_captain_session`) vẫn hiện ca HR đã chốt vì `exception_code = missing_checkout` còn nguyên sau khi chốt; domain cũ chỉ lọc `pending_review`, nhánh exception không loại `closed`.
- Domain thêm `('session_state', '!=', 'closed')`. Bỏ chốt ca đưa `session_state` về `pending_review` nên ca xuất hiện lại bình thường.
- Test mới `test_closed_session_leaves_captain_queue`: ca 15 giờ (missing_checkout) có trong queue → HR chốt thì biến mất → bỏ chốt thì trở lại.
- Version 19.0.1.3.54 → 19.0.1.3.55; commit `b107ce20c67`.
- Release `20261214-162936-b107ce20c677` (migration_risk none) deploy staging 16:30 ICT: `-u hr_attendance_portal` 27.6s, chỉ restart `kv-odoo-19-test-odoo-1`; HTTP 8269 `/web/login` + `/attendance` 200; DB `odoo_19_test` báo 19.0.1.3.55 và domain mới.
- `agent-verify.sh hr_attendance_portal` trên artifact vừa deploy PASS: 222 test, 0 failed / 0 error; `e2e-smoke.sh` PASS; 0 ERROR/Traceback trong log staging sau restart (traceback `cursor already closed` lúc shutdown là noise đã biết).
- Promote production 01:02 ICT ngày 15/12 (ngoài giờ chấm công): backup `/home/debian1/kv-odoo-releases/backups/odoo_19-pre-20261214-162936-b107ce20c677-20261215_010211.dump` (34 MB); `-u hr_attendance_portal` 26.3s; chỉ restart `kv-odoo19-prod-odoo-1`; HTTP local/public 200; DB `odoo_19` báo 19.0.1.3.55 và domain mới; 0 ERROR/Traceback sau restart.

### 2026-12-11 — Phát hiện client dùng script gọi API (portal 19.0.1.3.52)

- Thêm phân loại nguồn gửi punch (silent, flag-only) trên `hr.attendance.event`: `client_channel` = browser / webview / unknown / scripted / kiosk, kèm `client_ua_class`, `client_signals`, `user_agent`, `suspected_script`; `hr.attendance.portal_suspected_script` gắn cờ cả ca in/out nếu một punch là `scripted`.
- Zalo/Facebook/Messenger/Android-iOS webview được map thành `webview` và không bao giờ bị cờ. Chỉ UA không phải trình duyệt, hoặc client lạ không có Origin/Referer/Fetch metadata, mới thành `scripted`.
- Không đổi response API (không reject, không thêm field) nên nhân viên không biết bị phát hiện. HR lọc/nhóm theo **Suspected Script** ở Exceptions & Audit và danh sách chấm công.
- Migration `19.0.1.3.52` backfill: kiosk → `kiosk`, còn lại `unknown`; không gắn cờ dữ liệu lịch sử.
- Test: `agent-verify.sh hr_attendance_portal` trên artifact PASS, 221 test, 0 failed / 0 error. Template DB đã refresh trước khi gate.
- Deploy staging + prod release `20261211-191653-c30256b2baf5` (git `c30256b2baf5`, migration_risk schema). Backup `/home/debian1/kv-odoo-releases/backups/odoo_19-pre-20261211-191653-c30256b2baf5-20261211_192503.dump` (33 MB). `-u hr_attendance_portal`; chỉ restart `kv-odoo19-prod-odoo-1`; downtime ~7s; HTTP local/public 200; DB `odoo_19` báo `19.0.1.3.52`; 0 Traceback sau restart.
- Punch thật sau deploy: event 68156 (Zalo webview) success, face cosine 0.759; event 68155 (browser) rejected `unknown_location`. Hai event phát sinh đúng lúc `-u` (service cũ vẫn chạy) bị NULL channel, đã chuẩn hoá về `unknown`.

### 2026-12-11 — Sửa lỗi lưu/úp ảnh nhân viên: process_face() từ chối cosine_accept (portal 19.0.1.3.51)

- Triệu chứng production: HR bấm Lưu hoặc úp ảnh trong hồ sơ nhân viên → hộp thoại "Rất tiếc! / RPC_ERROR / Odoo Server Error" trên model `hr.employee`, xảy ra lúc 2026-12-11 02:01 GMT (09:01 ICT).
- Nguyên nhân: commit `24e255d8089` đưa `cosine_accept`/`cosine_review` vào `_attendance_face_gate_config()`; `hr_employee._enroll_attendance_face` splat nguyên dict vào `process_face()` nhưng hàm chỉ nhận `min_luma`/`mask_threshold` → `TypeError: process_face() got an unexpected keyword argument 'cosine_accept'`. Commit `.50` (`371bb7dc740`) chỉ vá đường punch `_analyze_face_image`, bỏ sót đường ghi ảnh nhân viên.
- Cách sửa: `process_face(..., **_gate_options)` hấp thụ các khóa gate còn lại (cosine do `compare_embeddings` tiêu thụ), cùng hợp đồng với `_analyze_face_image`.
- Test: thêm `test_gate_config_keys_are_accepted_by_process_face` và `test_employee_face_image_save_accepts_full_gate_config` (đúng đường `write(attendance_face_image)`).
- Version `hr_attendance_portal` 19.0.1.3.50 → 19.0.1.3.51.
- Kiểm chứng: `agent-verify.sh hr_attendance_portal` trên artifact `20261211-104402-3b02f17eda24` PASS (216 test, 0 failed / 0 error). Deploy staging 10:44 ICT rồi promote prod 10:52 ICT; backup `/home/debian1/kv-odoo-releases/backups/odoo_19-pre-20261211-104402-3b02f17eda24-20261211_105244.dump` (33 MB); `-u hr_attendance_portal`; chỉ restart `kv-odoo19-prod-odoo-1`; HTTP local/public 200; DB `odoo_19` báo `19.0.1.3.51`; 0 Traceback/ERROR sau deploy.

### 2026-12-10 — Configurable face similarity thresholds (portal 19.0.1.3.49)

- Thêm setting theo công ty `attendance_portal_face_cosine_accept` (mặc định 0.45) và `attendance_portal_face_cosine_review` (mặc định 0.30); ràng buộc `0 < review < accept ≤ 1`.
- `compare_embeddings()` nhận accept/review từ `_attendance_face_gate_config()`; UI ở Settings → Attendances → Attendance Portal.
- Đặt review = 0.40 nghĩa là dưới 40% bắt chụp lại, 40–45% ghi công + HR xác minh, ≥45% chấp nhận thẳng.
- Tests: thêm `test_cosine_thresholds_are_configurable`.

### 2026-12-10 — Immutable release model (staging + production)

- Thêm `/home/debian1/kv-odoo-releases/runtime`: `releases/<id>/{custom,utils,manifest.json,release.tar.gz,release.sha256}`, `envs/{staging,production}/current`, backups ở `backups/`.
- Tooling: `scripts/release-build.sh`, `scripts/release-deploy.sh`, `scripts/release-rollback.sh`; `scripts/deploy.sh` thành wrapper.
- Staging chuyển sang mount `runtime:/opt/odoo-release:ro`; addons path `envs/staging/current/custom`. Release đang chạy: `20261210-133726-e8c53d6f91f4` (git `e8c53d6f91f`).
- Production chuyển sang cùng mount; seed legacy release `20261210-133500-legacyprod` (đúng cây `release/custom` cũ, portal 19.0.1.3.47). `release/custom` không còn được mount.
- Verification: recreate staging 59s, prod 29s; HTTP local/public 200; prod module versions unchanged; 0 Traceback/ERROR sau recreate; `e2e-smoke.sh` PASS; rollback/redeploy staging PASS.
- DB backup migration: `/home/debian1/kv-odoo-releases/backups/odoo_19-pre-20261210-133500-legacyprod-20261210_133900.dump` (32 MB, 11,033 TOC lines).
- Chưa promote release staging mới lên production; chờ phê duyệt.

### 2026-12-10 — Quality gate: ảnh quá tối và khẩu trang

- Thêm vào `hr_attendance_portal` 19.0.1.3.48:
  - `evaluate_lighting()`: trung vị luminance (0-255) trên vùng ellipse của khuôn mặt, trước khi align; ngưỡng mặc định 45.
  - `classify_mask()`: MobileNetV2 ONNX `data/face_mask_mobilenetv2.onnx` (9.56 MB, MIT, SHA256 `fcc9e8d5...`), input NHWC 224x224 RGB, output index 0 = mask; ngưỡng mặc định 0.80.
  - Hai lý do mới `face_too_dark`, `face_masked` nằm trong `QUALITY_RECAPTURE`: chấm công và đăng ký khuôn mặt đều bắt chụp lại, không ghi `hr.attendance`.
  - Cấu hình theo công ty: bật/tắt từng check, `attendance_portal_face_min_luma`, `attendance_portal_face_mask_threshold`. Model thiếu → fail open, chỉ log WARNING.
  - Audit `hr.attendance.event`: `face_luma`, `face_mask_score`, `face_mask_checked`.
- Tests: thêm 6 test cho lighting, crop clamp, NHWC preprocessing, fail-open, model load, recapture set.
- Evidence: `./scripts/agent-verify.sh hr_attendance_portal` PASS, 0 failed / 0 error / 211 tests (247 module tests, 115.9s); `./init.sh` exit 0.
- Harness: template `odoo_19_test_tpl` thiếu index lõi (`ir_model_data_module_name_uniq_index`) — dump lúc `odoo_19_test` đang upgrade — làm `agent-verify` chết với `ON CONFLICT`. Đã refresh template; `agent-reset-testdb.sh` và `check-template-freshness.sh` giờ kiểm tra schema lõi, không chỉ kích thước và phiên bản module.
- Deploy staging 2026-12-10 12:02 +07: `./scripts/deploy.sh staging --modules hr_attendance_portal --apply`; `-u` 36s, restart odoo ~13s, HTTP local/public 200, module 19.0.1.3.48, 3 công ty có `dark_check=t`, `min_luma=45`, `mask_check=t`, `mask_threshold=0.80`; model load trong container trả `(1,2)`; `e2e-smoke.sh` PASS; 0 Traceback/ERROR trong log sau restart.
- Script `deploy.sh` staging được bổ sung `wait_http` sau restart để smoke không còn 000 giả.
- Template DB đã refresh từ `odoo_19_test` 3.48; `hr_attendance_offsystem` 14 test PASS sau refresh (trước đó đỏ vì template cũ thiếu cột `res_company.attendance_portal_face_*`).
- Bật/tắt bằng 2 checkbox trong Settings → Attendances → Attendance Portal. Rollback: tắt checkbox (không cần restart code).

### 2026-12-09 — Hợp nhất staging, mở rộng gate 8 module, deploy/restore tooling

- Hợp nhất staging: `kv-custom-repo` đã xoá; `docker-compose.yml` mount `KV-odoo/custom` + `KV-odoo/utils`; template DB làm mới từ `odoo_19_test` (2m28.6s).
- Sửa harness: `init.sh` guard theo đúng đường dẫn (repo staging cũng tên `KV-odoo`); doc-drift bỏ qua `$HOME`/`~`; ACM đã gỡ; `xpath_check` nhận module theo `--custom-root`; `agent-verify --all` thực sự chạy runtime (guard cũ coi chuỗi 0 là set).
- Gate mới: `check-feature-state.py`, `check-module-map.py`, `check-secrets.py`, `check-template-freshness.sh`; nối vào `init.sh`, Makefile, CI static.
- Toàn bộ 8 module vào gate: `--all` PASS 8/8, **337 test, 0 failed / 0 error**, không skip runtime (689s). Fix: KPI grid trống `is_fail=False`, `_read_group(date:day)`, quyền theo env; offsystem bỏ qua `MergedCell`, `sudo()` cho BM02, fixture theo tháng, base64; kv_locale bỏ `short_time_format`; portal cache/uid compute + fixture; employee/contract test theo Odoo 19 (`safe_eval`, `set_date_end`, `employee_termination`).
- Tooling: `deploy.sh` (dry-run mặc định, prod cần `--apply --yes-prod`, chặn 15:30), `check-env-parity.sh`, `restore-drill.sh`. Staging healthcheck đã bật và `healthy`; restore drill `source=77 drill=77 module, 598=598 bảng, 2m20s`.
- Evidence: 18 feature passing, 0 in_progress; `./init.sh` exit 0; parity 77/77, chỉ lệch `kv_locale` (staging 19.0.1.0.4 / prod 19.0.1.0.3); `hr_attendance_kpi` chưa có `vi.po` (nợ i18n).

### 2026-11-28 — Giai đoạn 1: Khởi tạo và System of Record

- Đọc lại Page kế hoạch `5e856e1b-a8a9-4261-bb2f-0e80ddf16f79`.
- Khảo sát repo `/home/debian1/kv-odoo-19-upgrade/kv-custom-repo` trên nhánh `19.0-upgrade` (HEAD trước khi bắt đầu: `edc965a140a`).
- Xác nhận 4 module custom, 14 file unit test (0 test trong `kv_hr_contract`), stack 73 module đã cài, HTTP `127.0.0.1:8269/web/login` và `/attendance` trả 200.
- Nhóm quyền ghi đúng theo DB / XML (không dùng tên nhớ sai):
  - `hr.group_hr_user` — Officer: Manage all employees / Chuyên viên: Quản lý toàn bộ nhân viên
  - `hr_attendance_portal.group_hr_attendance_site_captain` — Department Captain / **Đội trưởng bộ phận** (không phải "Đội trưởng bãi")
  - `base.group_system` — Role / Administrator / Cài đặt
  - `AI Read Only` — có trong DB test (id 116) nhưng **không có xmlid** trong `ir_model_data`
- `.gitignore` gốc đang bỏ qua mọi file chấm (`.*`); đã thêm ngoại lệ cho thư mục `.cursor` để rule được commit.
- Artifact đã thêm: xem danh sách trong commit Giai đoạn 1.
- Fresh Session Test đạt lúc 2026-11-28 09:09 +07 (UTC+7):
  - `./init.sh` exit 0; lần nguội 10.512s, hai lần sau 0.912s / 0.819s (dưới 10s khi đã ấm)
  - `AGENTS.md` 50 dòng; mọi path trong AGENTS.md và `.cursor/rules` tồn tại
  - `python3 -m json.tool feature_list.json` hợp lệ
  - HTTP `127.0.0.1:8269/web/login` và `/attendance` = 200
- `harness-p1-system-of-record` chuyển `passing` / `passes: true` với evidence ở trên.

## Việc đã biết còn lại (chưa làm ở Pha 1)

- Giai đoạn 2: lệnh verify đầy đủ, DB template/tạm, linter bất biến, ruff, Makefile
- Giai đoạn 3: unit test `kv_hr_contract`, smoke menu/i18n, e2e, evaluator
- Giai đoạn 4: clean-state, QUALITY.md, CI


### 2026-11-28 — Giai đoạn 2: Phản hồi máy móc và môi trường cô lập

- Artifact: `scripts/agent-verify.sh`, `scripts/agent-reset-testdb.sh`, `scripts/xpath_check.py`, `scripts/check-odoo19-invariants.py`, `scripts/installed-modules-19.txt`, `pyproject.toml`, `Makefile`.
- Template DB `odoo_19_test_tpl` tạo bằng `pg_dump`/`psql` từ `odoo_19_test` (không ngắt kết nối, không restart container). Sau đó chạy `rehearsal-resanitize.sql` và `IS_TEMPLATE true`. `odoo_19_test` vẫn 342 MB / 73 module; HTTP `/web/login` = 200.
- `./scripts/agent-reset-testdb.sh --create` / `--drop` chỉ chấp nhận tên `odoo_19_agent_*`; từ chối `odoo_19_test`.
- Linter ruff (standalone `~/.local/bin/ruff` 0.17.6, `pyproject.toml` chọn E9+F, bỏ qua F401/F841 và F821 trong `custom/**/scripts/**`) và `check-odoo19-invariants.py` + xpath trên 73 module: PASS.
- Runtime `./scripts/agent-verify.sh` (DB tạm, filestore riêng, không publish cổng, không đụng `odoo_19_test`):
  - `kv_hr_contract`: PASS (0 unit test trong module — đúng hiện trạng; nâng cấp sạch)
  - `hr_department_access`: static PASS; runtime 0 failed, 1 error / 6 tests — `test_cannot_read_or_create_outside_department` AccessError khi tạo `hr.version` (record rule phòng ban lúc create employee). Đã thêm `hr.group_hr_contract_manager` vào user test nhưng lỗi vẫn còn (không phải thiếu ACL). Đây là lỗi sẵn có, không bịt PASS.
  - `hr_employee_kv`: static PASS; runtime 0 failed, 1 error / 19 tests — `TestIntroLetterTemplates.test_thanh_nien_docx_build` `ValueError: Invalid field 'gender' in 'hr.employee'` (sót Odoo 19).
  - `hr_attendance_portal`: static PASS; runtime 5 failed, 23 errors / 130 tests (khoảng 6 phút). Lỗi rải API/security/session/IP/concurrency/HTTP — tồn đọng port 19, sẽ xử lý sau, không sửa hàng loạt trong Pha 2.
- Host không có `lxml`/`python3-venv` (PEP 668). ruff cài bằng installer standalone. xpath chạy trong container `kv-odoo-19-test-odoo-1`.


### 2026-11-28 — Giai đoạn 3: Cổng kép, phạm vi và chống tuyên bố xong sớm

- `custom/kv_hr_contract/tests/test_contract_autonumber.py`: 7 test, `./scripts/agent-verify.sh kv_hr_contract` PASS (0 fail / 0 error). Số HĐ không hard-code. PDF HTTP bị 500 (`create_pdf` gọi `strftime` trên date=False); test chỉ khóa URL `/contracts/pdf/<id>`.
- `custom/hr_employee_kv/tests/test_menus_and_i18n.py` + sửa `test_intro_letter_templates.py` (`gender` → `sex`): `./scripts/agent-verify.sh hr_employee_kv` PASS (24 test, 0 fail / 0 error).
- E2E: không dùng Playwright (không có trong image `kv-odoo:19`, không cài browser trên server). `./scripts/e2e-smoke.sh` PASS (HTTP + kiểm file widget). `get_views`/menu nằm ở unit test.
- `docs/evaluator-rubric.md`, `docs/sprint-contract.md`. Pass-gate vẫn yêu cầu evidence; phiên viết code không tự chấm đạt.

### 2026-11-28 — Giai đoạn 4: Clean-state, CI và chống entropy

- `docs/QUALITY.md`, `docs/clean-state-checklist.md`, `docs/PR-REVIEW-PRODUCTION.md`, `session-handoff.md`.
- `scripts/cleanup.sh` (idempotent, EXIT 0): dọn `/tmp/kv-odoo-agent-*`, leftover `odoo_19_agent_*` nếu có, `__pycache__` dưới custom/scripts. Không đụng `odoo_19_test` / template / production.
- `scripts/check-i18n-vi.py` EXIT 0: `hr_department_access` và `kv_hr_contract` chưa có `i18n/vi.po` (nợ sẵn, không `--strict`).
- `scripts/check-doc-drift.py` EXIT 0 (113 path trong AGENTS/docs/rules).
- `.github/workflows/odoo19-ci.yml`: job `static` chạy được trên GitHub-hosted (ruff, lxml, xpath trên cây Odoo vendored). Job `odoo-tests` `if: false`, `runs-on: self-hosted` vì image `kv-odoo:19` chỉ có trên server công ty; **chưa đăng ký runner, chưa trigger GitHub Actions** (không push). Tương đương job static đã chạy local: PASS.
- `./init.sh` (gắn thêm i18n + doc-drift) và `./scripts/e2e-smoke.sh` đều EXIT 0. HTTP login 200.

Nợ sản phẩm còn lại (không thuộc harness): test `hr_attendance_portal` (5 fail + 23 error / 130), AccessError `hr.version` khi tạo NV trong `hr_department_access`, `create_pdf` 500 khi thiếu date.

### 2026-11-28 — Sửa create_pdf khi thiếu ngày (staging 19)

- Nguyên nhân: `create_pdf` gọi `.strftime()` trên `birthday` và `identification_date` (Odoo để False khi trống). Cùng lớp lỗi với `contract_date_start` trống; `department_decode[department]` KeyError nếu tên phòng ban không có trong map.
- Cách sửa: `_fmt_date`, `_fmt_date_long`, `_pdf_text`; ô trống để trống; workplace fallback tên phòng ban; không in debug `print(date_end)`. Version module `19.0.1.2.1`.
- Trước: PDF HTTP 500; 7 unit test xanh (chưa gọi `create_pdf`).
- Sau: `./scripts/agent-verify.sh kv_hr_contract` EXIT 0, 42s, **0 failed, 0 error(s) of 10 tests** (thêm 3 test PDF: thiếu ngày tùy chọn, HĐ không xác định thời hạn, không có ngày bắt đầu).

### 2026-11-28 — Sửa AccessError khi tạo NV trong phòng ban được phép (staging 19)

- Nguyên nhân (Odoo 19): `hr.employee` `_inherits` `hr.version`. Version đầu được tạo *trước* khi có dòng nhân viên (`employee_id` trống) nên domain chỉ nhìn `employee_id.department_id` chặn hire hợp lệ. Sau đó `hr.employee._create` gọi `check_access("create")` trước khi gắn version, nên `department_id` (inherited) vẫn trống.
- Cách sửa: domain `hr.version` cho phép version chưa có `employee_id` khi `department_id` thuộc phạm vi (không OR trần `department_id` để tránh gán version cho NV ngoài phạm vi). Với `hr.employee` create, bỏ record rule (trống lúc check) và kiểm tra `department_id` từ vals. `hr_attendance_portal` chuyển tiếp tham số `mode`. Version `hr_department_access` 19.0.1.0.1, `hr_attendance_portal` 19.0.1.1.1.
- Trước: 1 error / 6 tests. Sau: `./scripts/agent-verify.sh hr_department_access` EXIT 0, ~70s, **0 failed, 0 error(s) of 6 tests**.

### 2026-11-28 — Sửa test/bug hr_attendance_portal trên Odoo 19 (staging 19)

- Trước: 5 failed + 23 error / 130 tests. Sau: `./scripts/agent-verify.sh hr_attendance_portal` EXIT 0, 354s, **0 failed, 0 error(s) of 130 tests**. Version `19.0.1.1.2`.
- Bug thật (sửa code):
  - Odoo 19 đổi `in_city`/`in_country_name` thành `in_location`. Portal vẫn truyền `city`/`country_name` nên `_attendance_action_change` ghi field không tồn tại (20 error). Map sang `location` và lọc key hợp lệ.
  - `_location_display_name` ưu tiên tên phòng ban thay vì tên bãi (workplace).
  - `order="complete_name"` trên `hr.department` lỗi vì field không còn stored.
  - Đội trưởng đọc `department.member_ids` / `employee.department_id` đụng `version_id` (groups `hr.group_hr_user`) → AccessError khi mở/lưu lịch OFF. Đọc bằng sudo.
- Test chỉnh (không xóa/skip), vì test lệch hành vi hoặc phụ thuộc cấu hình DB template:
  - Ca mở từ 22/10 quá ngưỡng 12h → ghi chú đúng là "Quên giờ ra" (không còn "Chưa ra").
  - `_session(20)` phải `check_out=False` (ca đóng 20 giờ sẽ chồng lên ca ngắn trong cùng test; `missing_checkout` chỉ đúng khi chưa ra).
  - `location_name` thống nhất theo tên bãi.
  - `test_face_not_enrolled_needs_review` set policy `needs_review` (DB template có thể đang để reject).

### 2026-11-28 — Thêm i18n/vi.po cho hr_department_access và kv_hr_contract (staging 19)

- Nguyên nhân: hai module chưa có `i18n/vi.po`; `check-i18n-vi.py` (không `--strict`) chỉ báo thiếu file, không fail.
- Cách làm: export chính thức bằng `odoo-bin i18n export -c /etc/odoo/odoo.conf -d odoo_19_test -l vi -o FILE MODULE` (Odoo 19, `-c` đứng sau subcommand; `-o` trên volume ghi được vì addons mount ro), rồi điền msgstr tiếng Việt. Giữ xmlid. Version `hr_department_access` 19.0.1.0.2, `kv_hr_contract` 19.0.1.2.2.
- Trước: không có vi.po. Sau: `python3 scripts/check-i18n-vi.py --strict` EXIT 0 (no gaps); `./scripts/agent-verify.sh hr_department_access` 0 failed / 0 error / 6 tests; `./scripts/agent-verify.sh kv_hr_contract` 0 failed / 0 error / 10 tests.

