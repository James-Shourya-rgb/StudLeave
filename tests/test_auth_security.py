from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from leaves.models import LeaveApplication

from .factory import PASSWORD, World, d, pdf_upload


class AuthenticationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.w = World()

    def login(self, username, password=PASSWORD, client=None):
        return (client or self.client).post(reverse("accounts:login"), {"username": username, "password": password})

    def test_successful_login_and_role_redirects(self):
        expected = {
            self.w.scholar: "/scholar/", self.w.sup_cse: "/review/", self.w.fic: "/review/",
            self.w.hod_cse: "/review/", self.w.doaa: "/review/", self.w.director: "/review/",
            self.w.admin: "/manage/",
        }
        for user, url in expected.items():
            c = Client()
            r = self.login(user.username, client=c)
            self.assertRedirects(r, url, msg_prefix=user.username)
            self.assertEqual(c.get(url).status_code, 200)
            self.assertRedirects(c.get("/"), url)

    def test_invalid_password(self):
        r = self.login(self.w.scholar.username, "wrong-password")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "username or password is incorrect")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(AuditLog.objects.filter(action="auth.failed").exists())

    def test_inactive_account_cannot_log_in(self):
        self.w.scholar.is_active = False
        self.w.scholar.save()
        r = self.login(self.w.scholar.username)
        self.assertContains(r, "deactivated")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_deactivated_while_logged_in_is_signed_out(self):
        self.client.force_login(self.w.scholar)
        self.w.scholar.is_active = False
        self.w.scholar.save()
        r = self.client.get(reverse("leaves:scholar_dashboard"))
        self.assertRedirects(r, reverse("accounts:login"))

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            self.login(self.w.scholar.username, "nope")
        r = self.login(self.w.scholar.username)  # correct password, but locked
        self.assertContains(r, "Too many failed attempts")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_anonymous_users_are_sent_to_login(self):
        for url in ["/scholar/", "/review/", "/manage/", "/notifications/", "/scholar/apply/"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/accounts/login/", r["Location"])

    def test_open_redirect_is_blocked(self):
        r = self.client.post(reverse("accounts:login") + "?next=https://evil.example.com/",
                             {"username": self.w.scholar.username, "password": PASSWORD})
        self.assertRedirects(r, "/scholar/")

    def test_logout_requires_post(self):
        self.client.force_login(self.w.scholar)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.client.post(reverse("accounts:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_is_hashed(self):
        self.assertNotEqual(self.w.scholar.password, PASSWORD)
        self.assertTrue(self.w.scholar.check_password(PASSWORD))


class AuthorisationTests(TestCase):
    def setUp(self):
        self.w = World()
        self.app = self.w.submit(self.w.scholar, self.w.medical, d(1), d(2))

    def test_role_pages_are_restricted(self):
        cases = [
            (self.w.scholar, ["/review/", "/manage/", "/manage/users/", "/manage/reports/scholars/"]),
            (self.w.sup_cse, ["/scholar/", "/scholar/apply/", "/manage/", "/manage/s/semesters/"]),
            (self.w.director, ["/scholar/apply/", "/manage/settings/"]),
            (self.w.admin, ["/scholar/apply/", "/review/"]),
        ]
        for user, urls in cases:
            self.client.force_login(user)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 403, f"{user.username} {url}")

    def test_other_scholar_cannot_view_application_pdf_or_documents(self):
        doc = self.app.documents.get()
        self.client.force_login(self.w.scholar_ece)
        for url in [reverse("leaves:application_detail", args=[self.app.pk]),
                    reverse("leaves:application_pdf", args=[self.app.pk]),
                    reverse("leaves:document_download", args=[self.app.pk, doc.pk])]:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertTrue(AuditLog.objects.filter(action="access.denied").exists())

    def test_hod_of_other_department_cannot_see_application(self):
        self.client.force_login(self.w.hod_ece)
        self.assertEqual(self.client.get(reverse("leaves:application_detail", args=[self.app.pk])).status_code, 403)
        r = self.client.get(reverse("leaves:review") + "?tab=all")
        self.assertNotContains(r, self.app.reference)

    def test_own_department_hod_and_institute_officers_can_see(self):
        for user in (self.w.hod_cse, self.w.doaa, self.w.director, self.w.sup_cse, self.w.admin):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("leaves:application_detail", args=[self.app.pk])).status_code,
                             200, user.username)

    def test_unrelated_supervisor_cannot_see(self):
        self.client.force_login(self.w.other_sup)
        self.assertEqual(self.client.get(reverse("leaves:application_detail", args=[self.app.pk])).status_code, 403)

    def test_decision_post_by_wrong_user_is_refused(self):
        step = self.app.steps.get(status="PENDING")
        self.client.force_login(self.w.director)
        r = self.client.post(reverse("leaves:decide", args=[self.app.pk]), {"step": step.pk, "action": "RECOMMEND"},
                             follow=True)
        self.assertContains(r, "not the approver for the current stage")
        step.refresh_from_db()
        self.assertEqual(step.status, "PENDING")

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.w.sup_cse)
        step = self.app.steps.get(status="PENDING")
        r = c.post(reverse("leaves:decide", args=[self.app.pk]), {"step": step.pk, "action": "RECOMMEND"})
        self.assertEqual(r.status_code, 403)
        step.refresh_from_db()
        self.assertEqual(step.status, "PENDING")

    def test_documents_are_not_publicly_served(self):
        doc = self.app.documents.get()
        self.assertNotIn("static", doc.file.path)
        self.client.logout()
        r = self.client.get(f"/media/{doc.file.name}")
        self.assertEqual(r.status_code, 404)

    def test_audit_log_is_append_only(self):
        entry = AuditLog.objects.first()
        with self.assertRaises(ValueError):
            entry.summary = "tampered"
            entry.save()
        with self.assertRaises(ValueError):
            entry.delete()


class UploadValidationTests(TestCase):
    def setUp(self):
        self.w = World()
        self.client.force_login(self.w.scholar)

    def post(self, upload):
        return self.client.post(reverse("leaves:apply"), {
            "category": self.w.medical.pk, "start_date": d(1).isoformat(), "end_date": d(1).isoformat(),
            "reason": "Fever and rest advised by doctor.", "declaration": "on", "documents": [upload]})

    def test_valid_pdf_is_accepted(self):
        r = self.post(pdf_upload())
        app = LeaveApplication.objects.get()
        self.assertRedirects(r, reverse("leaves:application_detail", args=[app.pk]))
        doc = app.documents.get()
        self.assertEqual(doc.content_type, "application/pdf")
        self.assertNotEqual(doc.file.name.split("/")[-1], "certificate.pdf")  # stored under a random name
        r = self.client.get(reverse("leaves:document_download", args=[app.pk, doc.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(b"".join(r.streaming_content).startswith(b"%PDF"))

    def test_disallowed_extension(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.post(SimpleUploadedFile("run.exe", b"MZ\x90\x00", content_type="application/octet-stream"))
        self.assertContains(r, "not an accepted file type")
        self.assertFalse(LeaveApplication.objects.exists())

    def test_fake_pdf_is_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.post(SimpleUploadedFile("cert.pdf", b"<script>alert(1)</script>", content_type="application/pdf"))
        self.assertContains(r, "does not look like a genuine PDF")

    def test_oversized_file_is_rejected(self):
        r = self.post(pdf_upload(size=5 * 1024 * 1024 + 10))
        self.assertContains(r, "larger than 5 MB")
