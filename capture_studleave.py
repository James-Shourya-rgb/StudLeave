"""Capture real StudLeave UI screenshots from a locally running Django server.

Run from the StudLeave project root after starting `python manage.py runserver`:
    python capture_studleave.py

Optional:
    STUDLEAVE_BASE_URL=http://127.0.0.1:8000 python capture_studleave.py
"""
from pathlib import Path
import os
import re
import sys
from playwright.sync_api import sync_playwright

BASE_URL = os.getenv("STUDLEAVE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
OUT = Path("docs/screenshots")
OUT.mkdir(parents=True, exist_ok=True)

# Demo credentials documented by the project. All demo accounts are fictional.
ACCOUNTS = {
    "scholar": ("thomas.shelby", "StudLeave@2026"),
    "supervisor": ("harvey.specter", "StudLeave@2026"),
    "faculty_incharge": ("severus.snape", "StudLeave@2026"),
    "hod": ("michael.corleone", "StudLeave@2026"),
    "doaa": ("albus.dumbledore", "StudLeave@2026"),
    "director": ("nick.fury", "StudLeave@2026"),
    "admin": ("T031", "StudLeaveAdmin@2026"),
}


def safe_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-").lower()


def snap(page, name: str):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True, animations="disabled")
    print(f"Saved {OUT / (name + '.png')}")


def login(page, username, password):
    page.goto(f"{BASE_URL}/accounts/login/", wait_until="networkidle")
    page.locator("#id_username").fill(username)
    page.locator("#id_password").fill(password)
    page.get_by_role("button", name=re.compile("sign in", re.I)).click()
    page.wait_for_load_state("networkidle")
    if "/accounts/login/" in page.url:
        raise RuntimeError(f"Login failed for {username}; check demo database/password.")


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page = context.new_page()

        # Public entry page.
        page.goto(f"{BASE_URL}/accounts/login/", wait_until="networkidle")
        snap(page, "01-login")

        # Scholar experience: dashboard, application form, history and balance.
        username, password = ACCOUNTS["scholar"]
        login(page, username, password)
        snap(page, "02-scholar-dashboard")
        for path, name in [
            ("/scholar/apply/", "03-apply-for-leave"),
            ("/scholar/applications/", "04-scholar-application-history"),
            ("/scholar/balance/", "05-scholar-leave-balance"),
        ]:
            page.goto(BASE_URL + path, wait_until="networkidle")
            if page.locator("body").count():
                snap(page, name)

        # Approval dashboards for each stage. The URL is shared; each account sees its own queue.
        for role in ["supervisor", "faculty_incharge", "hod", "doaa", "director"]:
            username, password = ACCOUNTS[role]
            # Logout through the app's POST form when present; a fresh browser context is simpler
            # and ensures each role is authenticated independently.
            role_context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
            role_page = role_context.new_page()
            login(role_page, username, password)
            snap(role_page, f"06-{safe_name(role)}-review-dashboard")
            role_context.close()

        # Admin portal: overview and selected management/report pages.
        username, password = ACCOUNTS["admin"]
        admin_context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        admin = admin_context.new_page()
        login(admin, username, password)
        snap(admin, "07-admin-overview")
        for path, name in [
            ("/manage/users/", "08-admin-users"),
            ("/manage/applications/", "09-admin-applications"),
            ("/manage/balances/", "10-admin-balances"),
            ("/manage/reports/", "11-admin-reports"),
            ("/manage/audit/", "12-admin-audit-log"),
        ]:
            admin.goto(BASE_URL + path, wait_until="networkidle")
            if admin.locator("body").count():
                snap(admin, name)
        admin_context.close()
        context.close()
        browser.close()

    print("\nDone. Add the generated PNG files from docs/screenshots/ to your README.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Screenshot capture failed: {exc}", file=sys.stderr)
        print("Confirm the Django server is running and the demo database is seeded.", file=sys.stderr)
        raise
