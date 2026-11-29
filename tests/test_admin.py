from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import HODAssignment, Role
from audit.models import AuditLog
from leaves.models import LedgerEntry, Semester, WorkflowRoute
from ta.models import TAAssignment

from .factory import PASSWORD, World, d

User = get_user_model()


class AdminPortalTests(TestCase):
    def setUp(self):
        self.w = World()
        self.client.force_login(self.w.admin)

    def user_payload(self, **extra):
        data = {"username": "new.scholar", "first_name": "Ellen", "last_name": "Ripley", "email": "e@example.com",
                "role": Role.SCHOLAR, "department": self.w.cse.pk, "is_active": "on", "roll_number": "PHD-NEW-1",
                "programme": "Ph.D.", "supervisor": self.w.sup_cse.pk, "password": "Str0ng-Pass-2026"}
        data.update(extra)
        return data

    def test_every_admin_page_loads(self):
        urls = ["overview", "users", "scholars", "faculty", "user_create", "supervisors", "routes", "applications",
                "balances", "reports", "settings", "audit"]
        for name in urls:
            self.assertEqual(self.client.get(reverse(f"adminpanel:{name}")).status_code, 200, name)
        for key in ["departments", "hods", "offices", "courses", "ta-assignments", "years", "semesters", "categories"]:
            self.assertEqual(self.client.get(reverse("adminpanel:crud_list", args=[key])).status_code, 200, key)
            self.assertEqual(self.client.get(reverse("adminpanel:crud_create", args=[key])).status_code, 200, key)

    def test_create_user_and_login(self):
        r = self.client.post(reverse("adminpanel:user_create"), self.user_payload())
        user = User.objects.get(username="new.scholar")
        self.assertRedirects(r, reverse("adminpanel:user_edit", args=[user.pk]))
        self.assertEqual((user.profile.role, user.profile.department, user.profile.supervisor),
                         (Role.SCHOLAR, self.w.cse, self.w.sup_cse))
        self.assertTrue(AuditLog.objects.filter(action="user.created").exists())
        c = self.client_class()
        self.assertTrue(c.login(username="new.scholar", password="Str0ng-Pass-2026"))

    def test_create_user_validation(self):
        r = self.client.post(reverse("adminpanel:user_create"),
                             self.user_payload(department="", roll_number="", password="123"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Scholars must belong to a department")
        self.assertContains(r, "Enter the scholar")
        self.assertFalse(User.objects.filter(username="new.scholar").exists())
        r = self.client.post(reverse("adminpanel:user_create"), self.user_payload(username=self.w.scholar.username))
        self.assertContains(r, "already taken")

    def test_edit_user_and_assign_department(self):
        url = reverse("adminpanel:user_edit", args=[self.w.scholar_ece.pk])
        data = self.user_payload(username=self.w.scholar_ece.username, roll_number="R-peter_parker",
                                 department=self.w.cse.pk, supervisor=self.w.sup_cse.pk, password="")
        self.client.post(url, data)
        self.w.scholar_ece.profile.refresh_from_db()
        self.assertEqual(self.w.scholar_ece.profile.department, self.w.cse)
        self.assertTrue(self.w.scholar_ece.check_password(PASSWORD))  # unchanged

    def test_activate_and_deactivate(self):
        url = reverse("adminpanel:user_toggle", args=[self.w.scholar.pk])
        self.client.post(url)
        self.w.scholar.refresh_from_db()
        self.assertFalse(self.w.scholar.is_active)
        self.client.post(url)
        self.w.scholar.refresh_from_db()
        self.assertTrue(self.w.scholar.is_active)
        self.client.post(reverse("adminpanel:user_toggle", args=[self.w.admin.pk]))
        self.w.admin.refresh_from_db()
        self.assertTrue(self.w.admin.is_active)

    def test_deactivating_approver_with_pending_work_warns(self):
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        r = self.client.post(reverse("adminpanel:user_toggle", args=[self.w.sup_cse.pk]), follow=True)
        self.assertContains(r, "still has 1 application")

    def test_assign_supervisor(self):
        self.client.post(reverse("adminpanel:supervisors"), {"scholar": self.w.scholar.pk, "supervisor": self.w.other_sup.pk})
        self.w.scholar.profile.refresh_from_db()
        self.assertEqual(self.w.scholar.profile.supervisor, self.w.other_sup)
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.other_sup)

    def test_assign_hod_replaces_previous(self):
        r = self.client.post(reverse("adminpanel:crud_create", args=["hods"]), {
            "department": self.w.cse.pk, "user": self.w.other_sup.pk, "start_date": d(0).isoformat(), "is_active": "on"})
        self.assertRedirects(r, reverse("adminpanel:crud_list", args=["hods"]))
        current = HODAssignment.objects.filter(department=self.w.cse).effective()
        self.assertEqual([a.user for a in current], [self.w.other_sup])
        old = HODAssignment.objects.get(department=self.w.cse, user=self.w.hod_cse)
        self.assertEqual(old.end_date, d(-1))  # previous term closed the day before

    def test_hod_must_be_faculty(self):
        r = self.client.post(reverse("adminpanel:crud_create", args=["hods"]), {
            "department": self.w.cse.pk, "user": self.w.scholar.pk, "start_date": d(0).isoformat(), "is_active": "on"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(HODAssignment.objects.get(department=self.w.cse, is_active=True).user, self.w.hod_cse)

    def test_configure_semester_and_validation(self):
        r = self.client.post(reverse("adminpanel:crud_create", args=["semesters"]), {
            "academic_year": self.w.ay1.pk, "term_number": 3, "name": "Summer", "start_date": d(10).isoformat(),
            "end_date": d(20).isoformat()})
        self.assertContains(r, "overlap")
        self.client.post(reverse("adminpanel:crud_edit", args=["semesters", self.w.s2.pk]), {
            "academic_year": self.w.ay1.pk, "term_number": 2, "name": "Even semester",
            "start_date": self.w.s2.start_date.isoformat(), "end_date": self.w.s2.end_date.isoformat(),
            "is_active": "on"})
        self.assertEqual(list(Semester.objects.filter(is_active=True)), [Semester.objects.get(pk=self.w.s2.pk)])
        self.assertEqual(Semester.objects.get(pk=self.w.s2.pk).name, "Even semester")

    def test_manage_ta_assignments(self):
        ta4 = User.objects.create_user("ta4", password=PASSWORD)
        from accounts.models import Profile
        Profile.objects.create(user=ta4, role=Role.SCHOLAR, department=self.w.cse, supervisor=self.w.sup_cse,
                               is_ta_scholar=True, roll_number="R-ta4")
        url = reverse("adminpanel:crud_create", args=["ta-assignments"])
        base = {"scholar": ta4.pk, "course": self.w.ds.pk, "faculty_in_charge": self.w.fic.pk, "is_active": "on",
                "is_primary": "on", "start_date": d(0).isoformat()}
        # substitute from another course is refused
        r = self.client.post(url, {**base, "eligible_substitutes": [self.w.ta3.pk]})
        self.assertContains(r, "must be assigned to the same course")
        r = self.client.post(url, {**base, "eligible_substitutes": [self.w.ta1.pk, self.w.ta2.pk]})
        self.assertRedirects(r, reverse("adminpanel:crud_list", args=["ta-assignments"]))
        t = TAAssignment.objects.get(scholar=ta4)
        self.assertEqual(set(t.eligible_substitutes.all()), {self.w.ta1, self.w.ta2})
        # deactivate
        self.client.post(reverse("adminpanel:crud_toggle", args=["ta-assignments", t.pk]))
        t.refresh_from_db()
        self.assertFalse(t.is_active)

    def test_non_ta_scholar_cannot_get_ta_assignment(self):
        r = self.client.post(reverse("adminpanel:crud_create", args=["ta-assignments"]), {
            "scholar": self.w.scholar.pk, "course": self.w.ds.pk, "faculty_in_charge": self.w.fic.pk,
            "is_active": "on", "start_date": d(0).isoformat()})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(TAAssignment.objects.filter(scholar=self.w.scholar).exists())

    def test_view_and_reassign_leave_records(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        r = self.client.get(reverse("adminpanel:applications") + "?status=PENDING")
        self.assertContains(r, app.reference)
        r = self.client.post(reverse("adminpanel:application_detail", args=[app.pk]),
                             {"approver": self.w.other_sup.pk, "reason": "Supervisor travelling"})
        self.assertRedirects(r, reverse("adminpanel:application_detail", args=[app.pk]))
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.other_sup)

    def test_balance_adjustment_via_admin(self):
        url = reverse("adminpanel:balance_detail", args=[self.w.scholar.pk])
        r = self.client.post(url, {"category": self.w.casual.pk, "semester": self.w.s1.pk, "days": 3, "reason": ""})
        self.assertFalse(LedgerEntry.objects.exists())
        self.client.post(url, {"category": self.w.casual.pk, "semester": self.w.s1.pk, "days": 3,
                               "reason": "Approved by DOAA"})
        self.assertEqual(LedgerEntry.objects.get().days, 3)

    def test_route_editor_requires_director_last(self):
        route = WorkflowRoute.objects.get(code="REGULAR")
        self.client.post(reverse("adminpanel:routes"), {"route": route.pk, "stages": "SUPERVISOR,DIRECTOR,HOD"})
        self.assertEqual(route.stage_list, ["SUPERVISOR", "HOD", "DOAA", "DIRECTOR"])
        self.client.post(reverse("adminpanel:routes"), {"route": route.pk, "stages": "SUPERVISOR,HOD,DIRECTOR"})
        self.assertEqual(route.stage_list, ["SUPERVISOR", "HOD", "DIRECTOR"])

    def test_edit_leave_policy(self):
        cat = self.w.casual
        r = self.client.get(reverse("adminpanel:crud_edit", args=["categories", cat.pk]))
        form = r.context["form"]
        data = {k: v for k, v in form.initial.items() if v is not None and k != "code"}
        data.update({"quota_per_semester": 12, "carry_forward_within_year": "on", "is_active": "on"})
        for b in ["allow_negative_balance", "requires_document", "requires_event_details", "ta_only", "allow_backdated"]:
            data.pop(b, None)
        self.client.post(reverse("adminpanel:crud_edit", args=["categories", cat.pk]), data)
        cat.refresh_from_db()
        self.assertEqual(cat.quota_per_semester, 12)
        self.assertEqual(cat.code, "CASUAL")

    def test_reports_render_and_export(self):
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        for key in ["scholars", "departments", "categories", "pending", "decisions", "ta", "balances"]:
            url = reverse("adminpanel:report", args=[key])
            self.assertEqual(self.client.get(url).status_code, 200, key)
            csv = self.client.get(url + "?format=csv")
            self.assertEqual(csv["Content-Type"], "text/csv; charset=utf-8", key)
            pdf = self.client.get(url + "?format=pdf")
            self.assertTrue(pdf.content.startswith(b"%PDF"), key)
        pending = self.client.get(reverse("adminpanel:report", args=["pending"]) + "?format=csv").content.decode()
        self.assertIn(self.w.scholar.get_full_name(), pending)

    def test_settings_update_is_audited(self):
        r = self.client.get(reverse("adminpanel:settings"))
        data = {k: v for k, v in r.context["form"].initial.items() if v not in (None, False)}
        data["max_upload_mb"] = 8
        self.client.post(reverse("adminpanel:settings"), data)
        from core.models import PortalSettings
        self.assertEqual(PortalSettings.load().max_upload_mb, 8)
        self.assertTrue(AuditLog.objects.filter(action="settings.updated").exists())

    def test_overview_flags_configuration_gaps(self):
        HODAssignment.objects.filter(department=self.w.ece).update(is_active=False)
        r = self.client.get(reverse("adminpanel:overview"))
        self.assertContains(r, "has scholars but no HOD whose term is current")


class SeedCommandTests(TestCase):
    def test_seed_is_repeatable_and_complete(self):
        from django.core.management import call_command
        from leaves.models import LeaveApplication
        call_command("seed_demo", verbosity=0, stdout=__import__("io").StringIO())
        counts = (User.objects.count(), LeaveApplication.objects.count(), TAAssignment.objects.count(),
                  HODAssignment.objects.count(), LedgerEntry.objects.count())
        call_command("seed_demo", verbosity=0, stdout=__import__("io").StringIO())
        self.assertEqual(counts, (User.objects.count(), LeaveApplication.objects.count(), TAAssignment.objects.count(),
                                  HODAssignment.objects.count(), LedgerEntry.objects.count()))
        statuses = set(LeaveApplication.objects.values_list("status", flat=True))
        self.assertEqual(statuses, {"PENDING", "APPROVED", "REJECTED", "WITHDRAWN"})
        self.assertGreaterEqual(HODAssignment.objects.filter(is_active=True).count(), 2)
        self.assertTrue(LeaveApplication.objects.filter(category__code="TA_LEAVE", substitute__isnull=False).exists())
        self.assertTrue(LeaveApplication.objects.filter(route__code="TA").exists())
        self.assertTrue(LeaveApplication.objects.filter(route__code="REGULAR").exists())
        self.assertTrue(User.objects.get(username="T031").check_password("StudLeaveAdmin@2026"))
        self.assertTrue(User.objects.get(username="thomas.shelby").check_password("StudLeave@2026"))
