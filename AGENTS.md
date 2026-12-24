# AGENTS.md — Kiến Việt Odoo 19

Repo custom HR cho Odoo 19 (`KV-odoo`, nhánh làm việc `19.0-upgrade`).
Mục tiêu không phải viết thật nhiều code, mà để phiên sau tiếp tục được mà không phải đoán.

PR luôn trỏ vào `19.0-upgrade` của `hmmm3012/KV-odoo` (nhánh mặc định `19.0` là Odoo gốc): `gh pr create -R hmmm3012/KV-odoo -B 19.0-upgrade`. Repo **công khai**: không đưa mật khẩu, tên host, đường dẫn server hay mô tả lỗ hổng vào commit, PR hoặc file mới.

Repo rất lớn. Clone nhanh:

```bash
git clone --filter=blob:none --sparse --single-branch -b 19.0-upgrade git@github.com:hmmm3012/KV-odoo.git
cd KV-odoo && git sparse-checkout set .cursor .github config custom deploy docs plans scripts utils
```

Chỉ làm việc trong `custom/`, `scripts/` và các file harness ở gốc repo.
Không sửa core `odoo/` hay `addons/`.

## Khởi động phiên

1. Chạy `pwd`, xác nhận đúng thư mục gốc repo này.
2. Đọc `PROGRESS.md` (trạng thái đã kiểm chứng và bước tiếp theo).
3. Đọc `feature_list.json` (chỉ có việc đang mở). Mỗi worktree làm một việc; nhiều worktree có thể làm song song.
4. Xem `git log --oneline -5` và `git status -sb`.
5. Chạy `./init.sh`.
6. Nếu kiểm tra nền đỏ: sửa nền trước, chưa làm tính năng mới.

## Ràng buộc cứng

- Không sửa core `odoo/` hay `addons/`. Không đụng production (`/home/debian1/KV-odoo`, compose `kv-odoo`, `hrmkienviet.ddns.net`) và không đụng staging Odoo 18 (`/home/debian1/KV-odoo-staging`, compose `kv-odoo-staging`).
- Không gây downtime server công ty từ 16:00 UTC+7 (giờ chấm công). Stack test `kv-odoo-19-test` / `odoo.psm.im` được phép làm trước mốc này, nhưng vẫn không đụng production.
- Không commit mật khẩu, API key, hay dữ liệu nhân sự thật / ảnh CCCD thật. Evidence chỉ lưu lệnh, kết quả và hash commit.
- Odoo 19: dùng `hr.version` (không còn `hr.contract`), field `sex` trên nhân viên (không ghi `gender`), `models.Constraint`, HTTP JSON `type="jsonrpc"`.
- Mọi view kế thừa phải được kiểm XPath trên đúng stack 77 module chỉ HR (đã gỡ `project`, `hr_timesheet`, `account`, `stock`).
- Không đánh `passing` / `passes: true` khi chưa có evidence kiểm chứng.
- DB anh Minh test tay là `odoo_19_test` trên `odoo.psm.im`. Kiểm chứng đầy đủ chạy trên DB tạm. Không làm bẩn `odoo_19_test`. Nếu bắt buộc phải cập nhật DB đó, chạy lại `/home/debian1/kv-odoo-19-upgrade/scripts/rehearsal-resanitize.sql`.

## Bản đồ ngắn (chi tiết nằm ở docs/)

- `custom/hr_attendance_portal` — cổng `/attendance`, GPS/WiFi, PIN, kiosk, Đội trưởng bộ phận
- `custom/hr_employee_kv` — mã NV, CCCD (nút Nhập hồ sơ bằng CCCD), badge, giấy GT, ẩn menu thừa, i18n
- `custom/hr_department_access` — giới hạn user theo phòng ban (`hr_authorized_department_ids`)
- `custom/kv_hr_contract` — số HĐ `HD.YYYY.NNN` trên `hr.version`, PDF `/contracts/pdf/<id>`
- `custom/hr_attendance_kpi` — KPI chấm công theo bãi: nhập liệu ngày, tổng hợp tháng, HR khoá
- `custom/hr_attendance_offsystem` — chốt công ngoài hệ thống, xuất BM02
- `custom/hr_attendance_chatbot` — khung chat trong backend, gọi kbs-ai-platform (kênh `odoo-web`); đề xuất chỉ ghi sau khi user xác nhận
- `custom/hr_attendance_bridge` — HTTP JSON bridge cho odoo-agent (Bearer JWT, with_user, đề xuất ghi trên Odoo sau khi user xác nhận)
- `custom/kv_locale` — định dạng ngày kiểu Việt (`dd/MM/yyyy`) cho web
- `custom/web_responsive` — giao diện web responsive (OCA)
- Stack test: project Docker `kv-odoo-19-test`, image `kv-odoo:19`, cổng `127.0.0.1:8269`, DB tay `odoo_19_test`, 77 module chỉ HR

## Kiểm chứng

- Khởi động / kiểm tra nền: `./init.sh`. Ngoài server công ty, script tự bỏ qua phần container và HTTP.
- **Test trên máy cá nhân:** `./scripts/local-verify.sh <ten_module>` (`--tags /<module>:<TestClass>` để chạy một lớp). Cần Docker; không dùng server, không để lại container. DB trắng với đủ mọi module, nên không thay thế `agent-verify.sh`.
- **Check trên PR chỉ là kiểm tra tĩnh** (job `static` trong `.github/workflows/odoo19-ci.yml`). PR xanh **không** có nghĩa là test Odoo đã chạy.
- **Bắt buộc trước mọi lần deploy (staging và production):** chạy test runtime trên server công ty, đúng commit sắp deploy: `./scripts/agent-verify.sh <ten_module>` cho từng module thay đổi, hoặc `--all`. Chưa chạy hoặc còn đỏ thì không deploy. Không có job tự động nào làm thay bước này.
- `agent-verify.sh` test đúng checkout đang đứng (không phải release trên staging), in ra commit, và báo đỏ nếu không có test nào chạy. Dòng cuối có `NOT CHECKED` nghĩa là có bước chưa kiểm được.
- `./scripts/agent-verify.sh --skip-runtime <ten_module>` chỉ chạy cổng tĩnh (không cần Docker), **không thay thế** test runtime.
- **GitHub:** đọc check của PR đúng một lần, không `--watch`, `sleep` hay hỏi lặp lại; kiểm chứng local là cổng chặn. Không chờ "no checks reported", job self-hosted đang xếp hàng, hay check bị chặn vì billing.
- Kiểm chứng đầy đủ theo module trên DB tạm: `./scripts/agent-verify.sh <ten_module>`; tất cả module: `--all`
- Tạo/xóa DB tạm, làm mới template: `./scripts/agent-reset-testdb.sh --create` / `--drop <name>` / `--refresh-template`
- Template có tươi không: `./scripts/check-template-freshness.sh`
- Trạng thái backlog: `./scripts/check-feature-state.py`
- Module map: `./scripts/check-module-map.py`; test đã được import: `./scripts/check-test-imports.py`; tự kiểm `agent-verify.sh` không cần server: `./scripts/test-agent-verify.sh`
- Quét secret: `./scripts/check-secrets.py`
- So khớp staging/prod: `./scripts/check-env-parity.sh`
- Build release: `./scripts/release-build.sh <git-sha> --migration-risk none|schema|data`
- Deploy release (dry-run mặc định): `./scripts/release-deploy.sh staging|prod <release-id|sha>` (prod cần `--apply --yes-prod`); xem `docs/RELEASES.md`
- Diễn tập restore trên staging: `./scripts/restore-drill.sh`

## Tài liệu chuyên đề (đọc khi đúng việc)

- `docs/RELEASES.md` — release artifact, promote staging → production, rollback
- `docs/ARCHITECTURE.md` — bản đồ 10 module custom và nhóm quyền
- `docs/ODOO19.md` — quy ước API / tương thích Odoo 19
- `docs/SAFETY.md` — ranh giới staging / production / DB test
- `.cursor/rules/odoo19-python.mdc`, `.cursor/rules/odoo19-views.mdc`, `.cursor/rules/odoo19-i18n.mdc`, `.cursor/rules/deploy-safety.mdc` — quy tắc theo glob
- `custom/<module>/AGENTS.md` — ràng buộc sát từng module
- `feature_list.json` — nguồn chân lý về việc cần làm và evidence
- `PROGRESS.md` — trạng thái và nhật ký gần nhất; mục cũ và việc đã xong ở `docs/archive/`
- `docs/evaluator-rubric.md`, `docs/sprint-contract.md` — chấm tách biệt và hợp đồng sprint UI
- `scripts/e2e-smoke.sh`, `scripts/staging-verify.sh` — smoke HTTP Tier 1; Tier 2 Playwright tùy chọn (`requirements-harness-web.txt`)
- `scripts/agent-verify.sh`, `scripts/agent-reset-testdb.sh` — kiểm chứng đầy đủ trên DB tạm
- `docs/QUALITY.md`, `docs/clean-state-checklist.md`, `docs/PR-REVIEW-PRODUCTION.md`, `session-handoff.md`
- `scripts/cleanup.sh`, `scripts/check-i18n-vi.py`, `scripts/check-doc-drift.py`
- `.github/workflows/odoo19-ci.yml` — check tĩnh trên PR (GitHub-hosted); `.github/workflows/odoo19-runtime.yml` — test runtime chạy tay, hiện chưa dùng được vì chưa có runner
