# An toàn môi trường — Odoo 19 Kiến Việt

Bất biến này phải được tôn trọng bằng hành động, không chỉ bằng lời nhắc. Linter `scripts/check-odoo19-invariants.py` bắt hostname production và sửa ngoài `custom/` / `scripts/`.

## Môi trường (không được nhầm)

| Môi trường | Đường dẫn / compose | Domain / cổng | Được phép làm gì |
| --- | --- | --- | --- |
| Production Odoo 19 | `/home/debian1/kv-odoo-19-prod`, compose `kv-odoo19-prod`; container `kv-odoo19-prod-odoo-1`; DB `odoo_19` trong `kv-odoo-db-1` (project `kv-odoo`) | `hrmkienviet.ddns.net`, `127.0.0.1:8069` | Chỉ khi user yêu cầu rõ: backup → `-u` trong container đang chạy → restart **chỉ** `kv-odoo19-prod-odoo-1`. Không `down`/`stop`, không restart DB/Apache. |
| Staging Odoo 19 | `/home/debian1/kv-odoo-19-upgrade`, compose `kv-odoo-19-test`; mount `/home/debian1/kv-odoo-releases/runtime` | `odoo.psm.im`, `127.0.0.1:8269` / `8272` | Được làm việc. Image `kv-odoo:19`. DB tay: `odoo_19_test`. |
| Legacy Odoo 18 | `/home/debian1/KV-odoo`, compose `kv-odoo` | — | Chỉ còn **DB container** `kv-odoo-db-1` chạy; Odoo 18 app đã dừng. Đây cũng là DB production 19. Không start lại app 18. |
| Đã xoá | `/home/debian1/KV-odoo-staging`, compose `kv-odoo-staging` | — | Project exited, thư mục không còn. Không khôi phục. |

`init.sh` chỉ *đọc* hoặc tạo DB tạm trên project `kv-odoo-19-test`. Không gọi `docker compose` với project `kv-odoo` (trừ `pg_dump` đọc trong `release-deploy.sh`) hay `kv-odoo-staging`.

## Mốc 16:00 UTC+7

Không gây downtime server công ty từ 16:00 UTC+7 (giờ nhân sự chấm công trên production). Stack test `kv-odoo-19-test` có thể làm việc trước mốc này, nhưng **production vẫn tuyệt đối không đụng** bất kỳ giờ nào. `scripts/deploy.sh` chặn deploy production từ 15:30 UTC+7 trừ khi có phê duyệt rõ ràng.

## Deploy và rollback

- **Trước mọi lần deploy (staging và production):** chạy `./scripts/agent-verify.sh <module>` (từng module thay đổi) hoặc `--all` trên server công ty, đúng commit sắp deploy. Check trên PR chỉ là kiểm tra tĩnh; chưa chạy test runtime hoặc còn đỏ thì không deploy.
- Build artifact từ commit: `./scripts/release-build.sh <git-sha> --migration-risk none|schema|data`.
- Dry-run mặc định: `./scripts/release-deploy.sh staging|prod <release-id|sha>`.
- Production chỉ chạy khi có `--apply --yes-prod`; script tự dump DB, giữ release cũ làm code rollback target, `-u` chỉ module thay đổi, và chỉ restart `kv-odoo19-prod-odoo-1`.
- Rollback code: `./scripts/release-rollback.sh prod <release-id|sha> --apply --yes-prod`. Với `migration_risk` schema/data, phải restore dump DB trước; code rollback không phải DB rollback.
- Chi tiết: `docs/RELEASES.md`.

## Bảo vệ `odoo_19_test`

- Đây là DB anh Minh dùng để test tay trên `odoo.psm.im`.
- Không chạy `-u`, `--test-enable`, uninstall, hay script ghi vào `odoo_19_test` trừ khi anh Minh yêu cầu rõ. Kiểm chứng đầy đủ dùng DB tạm clone từ template.
- Nếu buộc phải cập nhật `odoo_19_test` (ví dụ nâng cấp module theo yêu cầu), chạy lại `/home/debian1/kv-odoo-19-upgrade/scripts/rehearsal-resanitize.sql` để tắt cron, mail server, fetchmail và giữ `web.base.url=https://odoo.psm.im`.
- Stack test đã đặt `ODOO_MAX_CRON_THREADS=0`.

## Bí mật và dữ liệu cá nhân

- Không commit mật khẩu, API key, file `.env`, dump DB, ảnh CCCD thật, hay dữ liệu nhân sự thật.
- Test chỉ dùng dữ liệu tổng hợp (nhân viên giả, ảnh QR/OCR mẫu).
- Evidence trong `feature_list.json` / `PROGRESS.md` chỉ lưu lệnh, kết quả (PASS/FAIL, số test), và hash commit — không lưu PII.

## Git

- Làm việc trên nhánh local `19.0-upgrade`.
- Không `git push` trừ khi anh Minh yêu cầu rõ ràng.
- `.gitignore` gốc bỏ qua mọi file chấm (`.*`) trừ một số ngoại lệ; ngoại lệ `.cursor` đã được thêm để commit rule harness.
