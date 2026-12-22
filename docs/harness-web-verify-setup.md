# Harness web verify — Tier 1 & Tier 2 (Odoo 19)

**Áp dụng:** stack `kv-odoo-19-test`, DB **`odoo_19_test` only** (script từ chối `odoo`, `odoo_staging`, v.v.).  
**Bối cảnh:** bắt lỗi màn trắng sau login (menu / Owl / XPath) trước UAT trên https://odoo.psm.im.

## Secret / biến môi trường (không commit)

| Tên | Bắt buộc | Mô tả |
| --- | --- | --- |
| `STAGING_HARNESS_LOGIN` | Tier 1 & 2 | `login:password` user đọc-only hoặc admin test trên `odoo_19_test` |
| `STAGING_BASIC_AUTH_USER` | Tùy chọn | Basic Auth phía proxy (public URL `https://odoo.psm.im`) |
| `STAGING_BASIC_AUTH_PASSWORD` | Tùy chọn | Cặp với user trên |
| `STAGING_BASE_URL` | Tùy chọn | Mặc định `http://127.0.0.1:8269` trên debian; đặt `https://odoo.psm.im` khi chạy qua proxy + Basic Auth |
| `STAGING_HARNESS_WEB` | Tier 2 | `1` để bật Playwright (hoặc `staging-verify.sh --web`) |
| `STAGING_VERIFY_DB` | Tùy chọn | Mặc định `odoo_19_test` (chỉ tên DB test được phép) |
| `HARNESS_WEB_ARTIFACT_DIR` | Tùy chọn | Screenshot lỗi Tier 2 (mặc định `/tmp/harness-web-smoke`) |

### Cursor team (GitHub Actions self-hosted)

Chỉ áp dụng cho workflow chạy tay `.github/workflows/odoo19-runtime.yml`; hiện chưa có runner nên chưa dùng được. PR không chạy các bước này.

Trong repo **Settings → Secrets and variables → Actions** (runner `kv-odoo19`):

1. **Secret** `STAGING_HARNESS_LOGIN` = `user:password`
2. **Secret** (nếu curl qua `odoo.psm.im`) `STAGING_BASIC_AUTH_USER`, `STAGING_BASIC_AUTH_PASSWORD`
3. **Variable** `STAGING_HARNESS_WEB` = `1` khi muốn lần chạy tay có Tier 2 (cần Chromium trên runner)

### Debian deploy (`/home/debian1/kv-odoo-19-upgrade`)

Trong shell playbook hoặc `~/.config/kv-odoo-harness.env` (không commit):


    export STAGING_HARNESS_LOGIN='harness_ro:…'
    export STAGING_BASE_URL='http://127.0.0.1:8269'
    # Chỉ khi test qua domain public:
    # export STAGING_BASE_URL='https://odoo.psm.im'
    # export STAGING_BASIC_AUTH_USER='…'
    # export STAGING_BASIC_AUTH_PASSWORD='…'
    # Tier 2:
    # export STAGING_HARNESS_WEB=1

Cài Tier 2 một lần trên runner/debian:

    pip install --user -r requirements-harness-web.txt
    playwright install chromium

## Lệnh sau deploy

**Đầy đủ (shell menu + HTTP + tuỳ chọn web UI):**


    cd /path/to/KV-odoo
    source ~/.config/kv-odoo-harness.env   # nếu có
    ./scripts/staging-verify.sh

**Chỉ Tier 1 HTTP (nhanh, không Docker shell):**

    ./scripts/staging-verify.sh --http-smoke-only

**Bật Tier 2 Playwright:**

    export STAGING_HARNESS_WEB=1
    ./scripts/staging-verify.sh --web
    # hoặc
    ./scripts/staging-web-smoke.sh

**Smoke portal + Tier 1:**

    ./scripts/e2e-smoke.sh --http-smoke   # bắt buộc có STAGING_HARNESS_LOGIN

**Self-test không cần Odoo (CI / dev):**

    ./scripts/test-http-harness-smoke.sh

## Tier 1 vs Tier 2 — bắt gì?

| Triệu chứng (vd. incident màn trắng KPI/portal) | Tier 1 HTTP | Tier 2 Playwright |
| --- | --- | --- |
| `load_menus` traceback / 500 | Thường FAIL (mã ≠ 200 hoặc body HTML) | FAIL sau login |
| Body HTML thay vì JSON menu | **FAIL** (kiểm JSON) | Có thể PASS HTTP nhưng FAIL UI |
| Lỗi Owl / XPath / “cannot be located” trên client | Có thể PASS nếu API 200 | **FAIL** (console ERROR + screenshot) |
| `#oe_main_menu_navbar` (Odoo cũ) | — | Dùng `.o_web_client` / `.o_main_navbar` (Odoo 19) |
| Chỉ lỗi một view hiếm khi click | Không bắt | Một phần (sau login, không click hết menu) |

Tier 1 là **mặc định an toàn** khi chưa set secret → `SKIP (STAGING_HARNESS_LOGIN unset)`, không làm fail cả verify.

Tier 2 **SKIP** rõ ràng nếu chưa cài Playwright — không làm đỏ PR.

## An toàn

- Script **từ chối** DB prod (`odoo`, `odoo_staging`, …) và URL cổng production/staging 18 (`8069`, `8169`, `hrmkienviet.ddns.net`).
- Chỉ cho phép `odoo_19_test` hoặc clone `odoo_19_staging_verify*`.
- Không `-u`, không DROP trên staging live.