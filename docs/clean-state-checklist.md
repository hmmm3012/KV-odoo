# Clean-state checklist — kết thúc phiên

Phiên chỉ được coi là xong khi tất cả mục dưới đây đạt:

- [ ] `./init.sh` exit 0 (dưới 10 giây khi đã ấm), gồm module-map / feature-state / secret / template freshness.
- [ ] `./scripts/check-template-freshness.sh` xanh (template không cũ hơn `odoo_19_test`).
- [ ] Cổng kiểm chứng liên quan đã chạy (`./scripts/agent-verify.sh <module>` và/hoặc `./scripts/e2e-smoke.sh`).
- [ ] Sau deploy lên staging 19 (`odoo_19_test`): `./scripts/staging-verify.sh` (read-only; tùy chọn `STAGING_HARNESS_LOGIN` Tier 1 + `STAGING_HARNESS_WEB=1` / `--web` Tier 2).
- [ ] `PROGRESS.md` và `feature_list.json` khớp trạng thái thật (không `passes: true` khi thiếu evidence).
- [ ] Không để việc dở chưa ghi; việc đã merge không còn nằm ở `feature_list.json` dưới dạng `not_started`.
- [ ] Không để file debug/tạm: chạy `./scripts/cleanup.sh` (idempotent).
- [ ] Không commit mật khẩu, `.env`, dump DB, hay PII/ảnh CCCD thật.
- [ ] Không đụng production / staging 18 / không làm bẩn `odoo_19_test`.
- [ ] Commit sạch trên `19.0-upgrade` (không push trừ khi được yêu cầu).
- [ ] Nếu phiên dài: cập nhật `session-handoff.md`.
