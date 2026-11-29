#!/usr/bin/env python3
"""Tier 2 headless web smoke for Odoo 19 test stack (Playwright).

Runs only when STAGING_HARNESS_WEB=1 or invoked via staging-verify.sh --web.
Requires STAGING_HARNESS_LOGIN=user:password (never commit values).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

CONSOLE_ERROR_RE = re.compile(
    r"(Owl|XPath|cannot be located|Error:\s*An error occurred)",
    re.IGNORECASE,
)
WEB_CLIENT_SELECTORS = (
    ".o_web_client",
    "body.o_web_client",
    "nav.o_main_navbar",
    ".o_main_navbar",
)
ARTIFACT_DIR = Path(
    os.environ.get("HARNESS_WEB_ARTIFACT_DIR", "/tmp/harness-web-smoke")
)


def parse_login() -> tuple[str, str]:
    raw = os.environ.get("STAGING_HARNESS_LOGIN", "").strip()
    if not raw:
        print("SKIP (STAGING_HARNESS_LOGIN unset)", file=sys.stderr)
        raise SystemExit(0)
    if ":" not in raw:
        print("FAIL  STAGING_HARNESS_LOGIN must be user:password", file=sys.stderr)
        raise SystemExit(1)
    user, password = raw.split(":", 1)
    if not user or not password:
        print("FAIL  STAGING_HARNESS_LOGIN must be user:password", file=sys.stderr)
        raise SystemExit(1)
    return user, password


def base_url() -> str:
    return os.environ.get("STAGING_BASE_URL", "http://127.0.0.1:8269").rstrip("/")


def http_credentials() -> dict[str, str] | None:
    user = os.environ.get("STAGING_BASIC_AUTH_USER", "")
    password = os.environ.get("STAGING_BASIC_AUTH_PASSWORD", "")
    if user and password:
        return {"username": user, "password": password}
    return None


def refuse_prod_db() -> None:
    db = os.environ.get("STAGING_VERIFY_DB", "odoo_19_test")
    blocked = {
        "odoo",
        "postgres",
        "template0",
        "template1",
        "odoo_staging",
        "odoo_prod",
        "production",
    }
    if db in blocked:
        print(f"REFUSE: protected database '{db}'", file=sys.stderr)
        raise SystemExit(2)
    if not (db == "odoo_19_test" or db.startswith("odoo_19_staging_verify")):
        print(
            f"REFUSE: harness web verify only allows odoo_19_test or odoo_19_staging_verify* (got '{db}')",
            file=sys.stderr,
        )
        raise SystemExit(2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Odoo 19 harness Playwright web smoke")
    parser.add_argument(
        "--success-screenshot",
        action="store_true",
        help="Save a PNG on success (off by default)",
    )
    args = parser.parse_args()

    refuse_prod_db()

    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "SKIP (playwright not installed; pip install -r requirements-harness-web.txt && playwright install chromium)",
            file=sys.stderr,
        )
        return 0

    login_user, login_pass = parse_login()
    url = base_url()
    creds = http_credentials()

    page_errors: list[str] = []
    console_errors: list[str] = []

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    def on_page_error(exc: BaseException) -> None:
        page_errors.append(str(exc))

    def on_console(msg) -> None:
        if msg.type == "error":
            text = msg.text or ""
            if CONSOLE_ERROR_RE.search(text):
                console_errors.append(text)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(http_credentials=creds)
        page = context.new_page()
        page.on("pageerror", on_page_error)
        page.on("console", on_console)

        try:
            page.goto(f"{url}/web/login", wait_until="domcontentloaded", timeout=45_000)
            page.locator('input[name="login"]').fill(login_user)
            page.locator('input[name="password"]').fill(login_pass)
            page.locator('button[type="submit"], input[type="submit"]').first.click()

            deadline = time.time() + 60
            found = False
            while time.time() < deadline:
                for sel in WEB_CLIENT_SELECTORS:
                    if page.locator(sel).count() > 0:
                        found = True
                        break
                if found:
                    break
                page.wait_for_timeout(500)

            if not found:
                shot = ARTIFACT_DIR / f"fail-no-webclient-{stamp}.png"
                page.screenshot(path=str(shot), full_page=True)
                print(f"FAIL  web client selectors not found within 60s (screenshot {shot})")
                browser.close()
                return 1

            page.wait_for_timeout(1500)

            if page_errors:
                shot = ARTIFACT_DIR / f"fail-pageerror-{stamp}.png"
                page.screenshot(path=str(shot), full_page=True)
                print(f"FAIL  page errors: {page_errors[0][:200]} (screenshot {shot})")
                browser.close()
                return 1

            if console_errors:
                shot = ARTIFACT_DIR / f"fail-console-{stamp}.png"
                page.screenshot(path=str(shot), full_page=True)
                print(f"FAIL  console ERROR: {console_errors[0][:200]} (screenshot {shot})")
                browser.close()
                return 1

            if args.success_screenshot:
                ok_shot = ARTIFACT_DIR / f"pass-{stamp}.png"
                page.screenshot(path=str(ok_shot), full_page=True)
                print(f"PASS  web client loaded (screenshot {ok_shot})")
            else:
                print("PASS  web client loaded (headless)")
        except PlaywrightTimeout as exc:
            shot = ARTIFACT_DIR / f"fail-timeout-{stamp}.png"
            try:
                page.screenshot(path=str(shot), full_page=True)
            except Exception:
                pass
            print(f"FAIL  timeout: {exc} (screenshot {shot})")
            browser.close()
            return 1
        finally:
            try:
                browser.close()
            except Exception:
                pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())