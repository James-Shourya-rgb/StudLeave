from django.test import TestCase
from django.urls import reverse

from leaves.models import LeaveApplication

from .factory import World, d, pdf_upload


class ScholarViewTests(TestCase):
    def setUp(self):
        self.w = World()
        self.client.force_login(self.w.scholar)

    def apply(self, category, start, end, **extra):
        data = {"category": category.pk, "start_date": start.isoformat(), "end_date": end.isoformat(),
                "reason": "A clear reason for this leave request.", "declaration": "on",
                "contact_phone": "9999999999", "address_during_leave": "Home"}
        data.update(extra)
        return self.client.post(reverse("leaves:apply"), data)

    def test_dashboard_shows_balance_and_profile(self):
        r = self.client.get(reverse("leaves:scholar_dashboard"))
        self.assertContains(r, "Casual / Personal Leave balance")
        self.assertContains(r, self.w.sup_cse.get_full_name())
        self.assertContains(r, "days available")

    def test_submit_each_category_through_the_form(self):
        cases = [
            (self.w.casual, {}),
            (self.w.medical, {"documents": [pdf_upload()]}),
            (self.w.odl, {"event_name": "Conference", "event_organizer": "IEEE", "event_venue": "Delhi",
                          "event_purpose": "Paper presentation"}),
            (self.w.lwp, {}),
            (self.w.special, {}),
        ]
        for i, (cat, extra) in enumerate(cases):
            r = self.apply(cat, d(1 + i * 3), d(2 + i * 3), **extra)
            app = LeaveApplication.objects.get(category=cat)
            self.assertRedirects(r, reverse("leaves:application_detail", args=[app.pk]), msg_prefix=cat.code)
            self.assertEqual(app.total_days, 2)
            self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.sup_cse)
        self.assertEqual(LeaveApplication.objects.filter(scholar=self.w.scholar).count(), 5)

    def test_missing_declaration_blocks_submission(self):
        r = self.apply(self.w.casual, d(1), d(1), declaration="")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(LeaveApplication.objects.exists())

    def test_history_list_and_filters(self):
        self.apply(self.w.casual, d(1), d(1))
        self.apply(self.w.lwp, d(3), d(3))
        r = self.client.get(reverse("leaves:my_applications"))
        self.assertContains(r, "LV-", count=None)
        r = self.client.get(reverse("leaves:my_applications") + f"?category={self.w.lwp.pk}")
        self.assertContains(r, "Leave Without Pay")
        self.assertNotContains(r, "Casual / Personal Leave</td>")

    def test_tracking_shows_current_stage_and_approver(self):
        self.apply(self.w.casual, d(1), d(2))
        app = LeaveApplication.objects.get()
        r = self.client.get(reverse("leaves:application_detail", args=[app.pk]))
        self.assertContains(r, "Awaiting Supervisor")
        self.assertContains(r, f"Now with {self.w.sup_cse.get_full_name()}")
        self.assertContains(r, "Timeline")

    def test_rejection_reason_visible_to_scholar(self):
        from leaves.services.workflow import decide
        self.apply(self.w.casual, d(1), d(2))
        app = LeaveApplication.objects.get()
        s = app.steps.get(status="PENDING")
        decide(s.pk, self.w.sup_cse, "REJECT", "Progress review that week")
        r = self.client.get(reverse("leaves:application_detail", args=[app.pk]))
        self.assertContains(r, "Progress review that week")
        self.assertContains(r, "Not approved by")

    def test_pdf_download(self):
        self.apply(self.w.casual, d(1), d(2))
        app = LeaveApplication.objects.get()
        r = self.client.get(reverse("leaves:application_pdf", args=[app.pk]))
        self.assertEqual(r["Content-Type"], "application/pdf")
        content = b"".join(r.streaming_content)
        self.assertTrue(content.startswith(b"%PDF"))
        self.assertGreater(len(content), 1500)

    def test_withdraw_via_view(self):
        self.apply(self.w.casual, d(1), d(2))
        app = LeaveApplication.objects.get()
        self.client.post(reverse("leaves:withdraw", args=[app.pk]))
        app.refresh_from_db()
        self.assertEqual(app.status, "WITHDRAWN")

    def test_balance_page_lists_ledger_records(self):
        self.apply(self.w.casual, d(1), d(3))
        r = self.client.get(reverse("leaves:balance"))
        self.assertContains(r, "Reserved for pending application")
        self.assertContains(r, "12<small> days available")

    def test_balance_preview_endpoint(self):
        r = self.client.get(reverse("leaves:balance_preview"),
                            {"category": self.w.casual.pk, "start": d(1).isoformat(), "end": d(4).isoformat()})
        data = r.json()
        self.assertEqual(data["days"], 4)
        self.assertEqual(data["portions"][0]["available_after"], 11)
        self.assertEqual([s["stage"] for s in data["route"]], ["Supervisor", "HOD", "DOAA", "Director"])

    def test_notifications_page_and_mark_read(self):
        self.apply(self.w.casual, d(1), d(2))
        r = self.client.get(reverse("notifications:list"))
        self.assertContains(r, "submitted")
        self.client.post(reverse("notifications:mark_all_read"))
        self.assertFalse(self.w.scholar.notifications.filter(is_read=False).exists())


class ApproverViewTests(TestCase):
    def setUp(self):
        self.w = World()
        self.app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))

    def decide(self, user, action, comments=""):
        self.client.force_login(user)
        step = self.app.steps.get(status="PENDING")
        return self.client.post(reverse("leaves:decide", args=[self.app.pk]),
                                {"step": step.pk, "action": action, "comments": comments})

    def test_pending_queue_shows_only_current_approver(self):
        self.client.force_login(self.w.sup_cse)
        self.assertContains(self.client.get(reverse("leaves:review")), self.app.reference)
        self.client.force_login(self.w.hod_cse)
        r = self.client.get(reverse("leaves:review"))
        self.assertNotContains(r, "Review <svg")
        self.assertContains(r, "all caught up")

    def test_full_approval_through_views(self):
        for user, action in [(self.w.sup_cse, "RECOMMEND"), (self.w.hod_cse, "RECOMMEND"),
                             (self.w.doaa, "RECOMMEND"), (self.w.director, "APPROVE")]:
            r = self.decide(user, action, "Fine")
            self.assertRedirects(r, reverse("leaves:review"))
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "APPROVED")
        self.client.force_login(self.w.director)
        r = self.client.get(reverse("leaves:review") + "?tab=history")
        self.assertContains(r, self.app.reference)

    def test_double_submit_of_decision_is_harmless(self):
        self.client.force_login(self.w.sup_cse)
        step = self.app.steps.get(status="PENDING")
        url = reverse("leaves:decide", args=[self.app.pk])
        self.client.post(url, {"step": step.pk, "action": "RECOMMEND"})
        r = self.client.post(url, {"step": step.pk, "action": "RECOMMEND"}, follow=True)
        self.assertContains(r, "already been decided")
        self.assertEqual(self.app.events.filter(action="RECOMMENDED").count(), 1)

    def test_reject_without_reason_via_view(self):
        r = self.decide(self.w.sup_cse, "REJECT", "")
        self.client.get(r["Location"])
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "PENDING")

    def test_director_dashboard_marks_final_decision(self):
        for user in (self.w.sup_cse, self.w.hod_cse, self.w.doaa):
            self.decide(user, "RECOMMEND")
        self.client.force_login(self.w.director)
        r = self.client.get(reverse("leaves:review"))
        self.assertContains(r, "Final decision")
        r = self.client.get(reverse("leaves:application_detail", args=[self.app.pk]))
        self.assertContains(r, "Approve (final)")
        self.assertNotContains(r, 'value="RECOMMEND"')

    def test_doaa_search_and_filter(self):
        self.client.force_login(self.w.doaa)
        r = self.client.get(reverse("leaves:review"), {"tab": "all", "q": "Shelby", "status": "PENDING"})
        self.assertContains(r, self.app.reference)
        r = self.client.get(reverse("leaves:review"), {"tab": "all", "q": "Nobody"})
        self.assertNotContains(r, self.app.reference)

    def test_approver_sees_scholar_leave_record(self):
        self.client.force_login(self.w.sup_cse)
        r = self.client.get(reverse("leaves:application_detail", args=[self.app.pk]))
        self.assertContains(r, "Leave record")
        self.assertContains(r, "Your decision")
