from django.test import TestCase
from django.urls import reverse

from leaves.models import LeaveApplication
from leaves.services.workflow import ApplicationInvalid, decide, eligible_substitutes

from .factory import PASSWORD, World, d


class TALeaveServiceTests(TestCase):
    def setUp(self):
        self.w = World()

    def errors(self, scholar, **extra):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(scholar, self.w.ta_leave, d(3), d(4), **extra)
        return " ".join(ctx.exception.errors)

    def test_ta_scholar_can_apply_and_assignment_is_automatic(self):
        app = self.w.submit(self.w.ta1, self.w.ta_leave, d(3), d(4), substitute=self.w.ta2)
        self.assertEqual(app.ta_assignment, self.w.ta1_ds)
        self.assertEqual(app.substitute, self.w.ta2)
        self.assertEqual(app.route.code, "TA")
        self.assertEqual(app.steps.get(sequence=1).assigned_to, self.w.fic)

    def test_non_ta_scholar_is_refused_by_the_service(self):
        msg = self.errors(self.w.scholar, substitute=self.w.ta2)
        self.assertIn("only to scholars registered as Teaching Assistants", msg)
        self.assertFalse(LeaveApplication.objects.filter(scholar=self.w.scholar).exists())

    def test_ta_flag_without_active_assignment_is_refused(self):
        self.w.ta1_ds.is_active = False
        self.w.ta1_ds.save()
        self.assertIn("no active TA assignment", self.errors(self.w.ta1, substitute=self.w.ta2))

    def test_substitute_is_required(self):
        self.assertIn("substitute TA", self.errors(self.w.ta1))

    def test_substitute_must_be_configured_as_eligible(self):
        self.w.ta1_ds.eligible_substitutes.clear()
        self.assertIn("not an approved substitute", self.errors(self.w.ta1, substitute=self.w.ta2))

    def test_substitute_must_teach_same_course(self):
        # diana teaches Operating Systems, not Data Structures; even if wrongly listed she is rejected
        self.w.ta1_ds.eligible_substitutes.add(self.w.ta3)
        self.assertIn("same course", self.errors(self.w.ta1, substitute=self.w.ta3))
        self.assertNotIn(self.w.ta3, list(eligible_substitutes(self.w.ta1_ds)))

    def test_inactive_substitute_rejected(self):
        self.w.ta2.is_active = False
        self.w.ta2.save()
        self.assertIn("not an approved substitute", self.errors(self.w.ta1, substitute=self.w.ta2))

    def test_substitute_on_leave_rejected(self):
        self.w.submit(self.w.ta2, self.w.lwp, d(3), d(3))
        self.assertIn("has leave booked", self.errors(self.w.ta1, substitute=self.w.ta2))

    def test_substitute_not_allowed_on_ordinary_leave(self):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.ta1, self.w.casual, d(3), d(4), substitute=self.w.ta2)
        self.assertIn("only be named on a TA Leave", " ".join(ctx.exception.errors))

    def test_another_scholars_assignment_cannot_be_used(self):
        self.assertIn("Select which of your active TA assignments",
                      self.errors(self.w.ta1, ta_assignment=self.w.ta2_ds, substitute=self.w.ta2))

    def test_ta_leave_full_route_to_director(self):
        app = self.w.submit(self.w.ta1, self.w.ta_leave, d(3), d(4), substitute=self.w.ta2)
        for user, action in [(self.w.fic, "RECOMMEND"), (self.w.hod_cse, "RECOMMEND"), (self.w.doaa, "RECOMMEND"),
                             (self.w.director, "APPROVE")]:
            s = app.steps.get(status="PENDING")
            self.assertEqual(s.assigned_to, user)
            decide(s.pk, user, action)
        app.refresh_from_db()
        self.assertEqual(app.status, "APPROVED")
        self.assertTrue(self.w.ta2.notifications.filter(title__icontains="Substitute duty confirmed").exists())


class TALeaveViewTests(TestCase):
    def setUp(self):
        self.w = World()

    def post_ta_leave(self, user, **extra):
        self.client.login(username=user.username, password=PASSWORD)
        data = {"category": self.w.ta_leave.pk, "start_date": d(3).isoformat(), "end_date": d(4).isoformat(),
                "reason": "Need leave from tutorials for a family event.", "declaration": "on",
                "substitute": self.w.ta2.pk}
        data.update(extra)
        return self.client.post(reverse("leaves:apply"), data)

    def test_ta_leave_option_hidden_for_non_ta_and_shown_for_ta(self):
        self.client.login(username=self.w.scholar.username, password=PASSWORD)
        self.assertNotContains(self.client.get(reverse("leaves:apply")), "TA Leave</strong>")
        self.client.login(username=self.w.ta1.username, password=PASSWORD)
        self.assertContains(self.client.get(reverse("leaves:apply")), "TA Leave</strong>")

    def test_crafted_post_from_non_ta_is_rejected_on_backend(self):
        r = self.post_ta_leave(self.w.scholar)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "available only to scholars registered as Teaching Assistants")
        self.assertFalse(LeaveApplication.objects.exists())

    def test_ta_scholar_submits_through_view(self):
        r = self.post_ta_leave(self.w.ta1)
        app = LeaveApplication.objects.get()
        self.assertRedirects(r, reverse("leaves:application_detail", args=[app.pk]))
        self.assertEqual((app.ta_assignment, app.substitute), (self.w.ta1_ds, self.w.ta2))

    def test_view_rejects_ineligible_substitute(self):
        r = self.post_ta_leave(self.w.ta1, substitute=self.w.ta3.pk)
        self.assertContains(r, "not an approved substitute")
        self.assertFalse(LeaveApplication.objects.exists())

    def test_faculty_in_charge_sees_substitute_on_review(self):
        self.post_ta_leave(self.w.ta1)
        self.client.login(username=self.w.fic.username, password=PASSWORD)
        r = self.client.get(reverse("leaves:review"))
        self.assertContains(r, "Substitute TA")
        self.assertContains(r, self.w.ta2.get_full_name())
