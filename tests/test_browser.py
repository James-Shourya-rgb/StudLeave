"""End-to-end browser tests with Playwright (Chromium).

Skipped automatically if Playwright or its browser is not installed:
    pip install playwright && python -m playwright install chromium
"""
import os
import unittest

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

from leaves.models import LeaveApplication
from leaves.services import balance as bal

from .factory import PASSWORD, World, d

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as _p:
        _b = _p.chromium.launch()
        _b.close()
    PLAYWRIGHT = True
except Exception:  # pragma: no cover - environment dependent
    PLAYWRIGHT = False


@unittest.skipUnless(PLAYWRIGHT, "Playwright/Chromium not installed")
class BrowserWorkflowTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        super().tearDownClass()

    def setUp(self):
        self.w = World()
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.page.set_default_timeout(10000)
        self.js_errors = []
        self.page.on("pageerror", lambda e: self.js_errors.append(str(e)))

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.js_errors, [])

    def login(self, user):
        p = self.page
        p.context.clear_cookies()
        p.goto(self.live_server_url + "/accounts/login/")
        p.fill("#id_username", user.username)
        p.fill("#id_password", PASSWORD)
        p.click("button[type=submit]")
        p.wait_for_load_state()

    def test_apply_and_approve_through_the_ui(self):
        p = self.page
        self.login(self.w.scholar)
        self.assertIn("/scholar/", p.url)
        p.click("text=Apply for leave >> nth=0")
        p.locator("label.cat-option", has_text="Casual / Personal").click()
        p.fill("#id_start_date", d(3).isoformat())
        p.fill("#id_end_date", d(5).isoformat())
        p.locator("#id_end_date").dispatch_event("change")
        p.wait_for_selector("#preview .days")
        self.assertIn("3", p.inner_text("#preview .days"))
        self.assertIn(self.w.sup_cse.get_full_name(), p.inner_text("#preview"))
        p.fill("#id_reason", "Family function out of town.")
        p.check("#id_declaration")
        p.click("button:has-text('Submit application')")
        p.wait_for_selector("text=Awaiting Supervisor")
        app = LeaveApplication.objects.get()
        self.assertEqual(bal.semester_balance(self.w.scholar, self.w.casual, self.w.s1).reserved, 3)

        for user, choice in [(self.w.sup_cse, "Recommend"), (self.w.hod_cse, "Recommend"),
                             (self.w.doaa, "Recommend"), (self.w.director, "Approve (final)")]:
            self.login(user)
            p.click("a.btn:has-text('Review')")
            p.locator("label.choice", has_text=choice).click()
            p.fill("#id_comments", "Looks fine.")
            p.click("[data-decision-submit]")
            p.wait_for_selector("dialog.confirm[open]")
            p.click("dialog.confirm [data-confirm-ok]")
            p.wait_for_selector(".alert.success")

        app.refresh_from_db()
        self.assertEqual(app.status, "APPROVED")
        self.login(self.w.scholar)
        self.assertIn("12", p.inner_text(".big-number"))
        p.goto(self.live_server_url + f"/applications/{app.pk}/")
        self.assertIn("Final approval given", p.content())

    def test_rejection_requires_reason_in_ui(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(3), d(3))
        p = self.page
        self.login(self.w.sup_cse)
        p.goto(self.live_server_url + f"/applications/{app.pk}/")
        p.locator("label.choice", has_text="Reject").click()
        p.click("[data-decision-submit]")
        self.assertFalse(p.is_visible("dialog.confirm[open]"))  # blocked: no reason given
        p.fill("#id_comments", "Clashes with the progress seminar.")
        p.click("[data-decision-submit]")
        p.click("dialog.confirm [data-confirm-ok]")
        p.wait_for_selector(".alert.success")
        app.refresh_from_db()
        self.assertEqual(app.status, "REJECTED")

    def test_ta_leave_form_fills_substitutes_automatically(self):
        p = self.page
        self.login(self.w.ta1)
        p.goto(self.live_server_url + "/scholar/apply/")
        self.assertFalse(p.is_visible("#id_substitute"))
        p.locator("label.cat-option", has_text="TA Leave").click()
        self.assertTrue(p.is_visible("#id_substitute"))
        options = p.locator("#id_substitute option").all_inner_texts()
        self.assertIn(self.w.ta2.get_full_name(), options)
        self.assertNotIn(self.w.ta3.get_full_name(), options)

    def test_non_ta_scholar_does_not_see_ta_leave(self):
        self.login(self.w.scholar)
        self.page.goto(self.live_server_url + "/scholar/apply/")
        self.assertEqual(self.page.locator("label.cat-option", has_text="TA Leave").count(), 0)

    def test_mobile_navigation(self):
        p = self.browser.new_page(viewport={"width": 390, "height": 844})
        try:
            p.context.add_cookies(self.page.context.cookies())
            self.page = p
            self.login(self.w.scholar)
            self.assertFalse(p.locator(".sidebar").is_visible() and p.locator(".sidebar").bounding_box()["x"] >= 0)
            p.click("[data-nav-toggle]")
            p.wait_for_timeout(300)
            self.assertGreaterEqual(p.locator(".sidebar").bounding_box()["x"], -1)
            p.click(".sidebar >> text=Leave balance")
            p.wait_for_url("**/scholar/balance/")
        finally:
            p.close()
            self.page = self.browser.new_page()
