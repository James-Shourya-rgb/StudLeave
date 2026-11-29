"""Review fixes: stage-specific reassignment, TA assignment periods and effective-dated approvers."""
from django.test import TestCase
from django.urls import reverse

from accounts.models import HODAssignment, OfficeHolder, Role
from leaves.models import LeaveApplication
from leaves.services import routing
from leaves.services.workflow import ApplicationInvalid, WorkflowError, decide, reassign_current_step
from ta.models import TAAssignment

from .factory import World, d, make_user


def advance(app, times):
    for _ in range(times):
        s = app.steps.get(status="PENDING")
        decide(s.pk, s.assigned_to, "RECOMMEND")
    return app.steps.get(status="PENDING")


class StageSpecificReassignmentTests(TestCase):
    def setUp(self):
        self.w = World()
        self.fic2 = make_user("fic_two", Role.FACULTY_INCHARGE, self.w.cse)
        self.spare_doaa = make_user("doaa_spare", Role.DOAA)
        self.spare_dir = make_user("dir_spare", Role.DIRECTOR)

    def refused(self, app, user, contains):
        with self.assertRaises(WorkflowError) as ctx:
            reassign_current_step(app.pk, user, self.w.admin, "Testing")
        self.assertIn(contains, str(ctx.exception))

    def test_supervisor_stage_accepts_only_thesis_supervisors(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        for wrong in (self.w.fic, self.w.hod_cse, self.w.doaa, self.w.director, self.w.scholar_ece):
            self.refused(app, wrong, "Thesis Supervisor")
        self.refused(app, self.w.sup_cse, "already the approver")
        reassign_current_step(app.pk, self.w.other_sup, self.w.admin, "On leave")
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.other_sup)

    def test_faculty_incharge_stage_accepts_only_faculty_incharge(self):
        app = self.w.submit(self.w.ta1, self.w.casual, d(1), d(1))
        for wrong in (self.w.sup_cse, self.w.hod_cse, self.w.doaa):
            self.refused(app, wrong, "Faculty In-charge")
        reassign_current_step(app.pk, self.fic2, self.w.admin, "Course handed over")
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.fic2)

    def test_hod_stage_rejects_wrong_department_and_wrong_role(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        advance(app, 1)
        self.refused(app, self.w.hod_ece, "current Head of Computer Science")  # HOD, wrong department
        self.refused(app, self.w.other_sup, "current Head of Computer Science")  # not an HOD at all
        # A future CSE HOD is not yet eligible; once current, they are.
        HODAssignment.objects.create(department=self.w.cse, user=self.w.other_sup, start_date=d(5))
        self.refused(app, self.w.other_sup, "current Head of Computer Science")
        HODAssignment.objects.filter(user=self.w.other_sup).update(start_date=d(0))
        reassign_current_step(app.pk, self.w.other_sup, self.w.admin, "Acting HOD")

    def test_doaa_and_director_stages_require_current_office_holder(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        advance(app, 2)
        self.refused(app, self.spare_dir, "current DOAA")
        self.refused(app, self.spare_doaa, "current DOAA")  # DOAA role but holds no current office
        OfficeHolder.objects.create(office="DOAA", user=self.spare_doaa, start_date=d(-10), end_date=d(-1))
        self.refused(app, self.spare_doaa, "current DOAA")  # expired term
        advance(app, 1)
        self.refused(app, self.w.doaa, "current Director")
        self.refused(app, self.spare_dir, "current Director")

    def test_admin_dropdown_lists_only_eligible_people_for_current_stage(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        self.client.force_login(self.w.admin)
        url = reverse("adminpanel:application_detail", args=[app.pk])
        choices = set(self.client.get(url).context["form"].fields["approver"].queryset)
        self.assertEqual(choices, {self.w.other_sup, self.w.sup_ece})  # Thesis Supervisors only; current one excluded
        advance(app, 1)
        self.assertEqual(set(self.client.get(url).context["form"].fields["approver"].queryset), set())
        r = self.client.post(url, {"approver": self.w.hod_ece.pk, "reason": "x"})
        self.assertContains(r, "Choose an approver and give a reason")
        self.assertContains(r, "Nobody else is currently eligible")
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.hod_cse)


class TAAssignmentPeriodTests(TestCase):
    def setUp(self):
        self.w = World()

    def errors(self, scholar, start, end, **extra):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(scholar, self.w.ta_leave, start, end, **extra)
        return " ".join(ctx.exception.errors)

    def test_future_assignment_does_not_cover_earlier_leave(self):
        TAAssignment.objects.filter(pk=self.w.ta1_ds.pk).update(start_date=d(10))
        self.assertIn("must fall entirely within", self.errors(self.w.ta1, d(3), d(4), substitute=self.w.ta2))

    def test_expired_assignment(self):
        TAAssignment.objects.filter(pk=self.w.ta1_ds.pk).update(start_date=d(-100), end_date=d(1))
        self.assertIn("must fall entirely within", self.errors(self.w.ta1, d(3), d(4), substitute=self.w.ta2))

    def test_request_crossing_assignment_end_date(self):
        TAAssignment.objects.filter(pk=self.w.ta1_ds.pk).update(end_date=d(5))
        self.assertIn("must fall entirely within", self.errors(self.w.ta1, d(4), d(6), substitute=self.w.ta2))
        app = self.w.submit(self.w.ta1, self.w.ta_leave, d(4), d(5), substitute=self.w.ta2)  # last valid day OK
        self.assertEqual(app.ta_assignment, self.w.ta1_ds)

    def test_future_assignment_covering_future_leave_is_accepted(self):
        TAAssignment.objects.filter(pk__in=[self.w.ta1_ds.pk, self.w.ta2_ds.pk]).update(start_date=d(10))
        app = self.w.submit(self.w.ta1, self.w.ta_leave, d(12), d(13), substitute=self.w.ta2)
        self.assertEqual(app.steps.get(status="PENDING").assigned_to, self.w.fic)

    def test_substitute_with_expired_assignment(self):
        TAAssignment.objects.filter(pk=self.w.ta2_ds.pk).update(end_date=d(1))
        self.assertIn("does not cover the whole leave period", self.errors(self.w.ta1, d(3), d(4), substitute=self.w.ta2))

    def test_substitute_with_future_assignment(self):
        TAAssignment.objects.filter(pk=self.w.ta2_ds.pk).update(start_date=d(10))
        self.assertIn("does not cover the whole leave period", self.errors(self.w.ta1, d(3), d(4), substitute=self.w.ta2))

    def test_substitute_assignment_ending_mid_leave(self):
        TAAssignment.objects.filter(pk=self.w.ta2_ds.pk).update(end_date=d(4))
        self.assertIn("does not cover the whole leave period", self.errors(self.w.ta1, d(3), d(5), substitute=self.w.ta2))

    def test_substitute_period_split_across_two_assignments_is_not_enough(self):
        TAAssignment.objects.filter(pk=self.w.ta2_ds.pk).update(end_date=d(4))
        TAAssignment.objects.create(scholar=self.w.ta2, course=self.w.ds, faculty_in_charge=self.w.fic,
                                    start_date=d(5))
        self.assertIn("does not cover", self.errors(self.w.ta1, d(3), d(6), substitute=self.w.ta2))

    def test_general_leave_of_ta_scholar_uses_assignment_effective_today(self):
        TAAssignment.objects.filter(pk=self.w.ta1_ds.pk).update(end_date=d(-1))
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.ta1, self.w.casual, d(3), d(4))
        self.assertIn("TA assignment", " ".join(ctx.exception.errors))

    def test_preview_warns_when_dates_fall_outside_assignment(self):
        TAAssignment.objects.filter(pk=self.w.ta1_ds.pk).update(end_date=d(5))
        self.client.force_login(self.w.ta1)
        data = self.client.get(reverse("leaves:balance_preview"), {
            "category": self.w.ta_leave.pk, "start": d(4).isoformat(), "end": d(7).isoformat()}).json()
        self.assertTrue(any("TA Leave must fall inside it" in w for w in data["warnings"]))

    def test_admin_form_rejects_substitute_not_teaching_course_during_period(self):
        self.client.force_login(self.w.admin)
        TAAssignment.objects.filter(pk=self.w.ta2_ds.pk).update(end_date=d(-50))
        ta4 = make_user("ta_four", Role.SCHOLAR, self.w.cse, self.w.sup_cse, is_ta=True)
        r = self.client.post(reverse("adminpanel:crud_create", args=["ta-assignments"]), {
            "scholar": ta4.pk, "course": self.w.ds.pk, "faculty_in_charge": self.w.fic.pk, "is_active": "on",
            "start_date": d(0).isoformat(), "eligible_substitutes": [self.w.ta2.pk]})
        self.assertContains(r, "during this period")


class EffectiveApproverTests(TestCase):
    def setUp(self):
        self.w = World()

    def blocked(self, contains):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        self.assertIn(contains, " ".join(ctx.exception.errors))

    def test_current_hod_is_resolved(self):
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar), self.w.hod_cse)

    def test_future_hod_cannot_receive_applications(self):
        HODAssignment.objects.filter(department=self.w.cse).update(start_date=d(3))
        self.assertIsNone(routing.resolve_stage_user("HOD", self.w.scholar))
        self.blocked("Head of Department")

    def test_expired_hod_cannot_receive_applications(self):
        HODAssignment.objects.filter(department=self.w.cse).update(end_date=d(-1))
        self.assertIsNone(routing.resolve_stage_user("HOD", self.w.scholar))
        self.blocked("Head of Department")

    def test_hod_whose_term_ends_today_is_still_current(self):
        HODAssignment.objects.filter(department=self.w.cse).update(end_date=d(0))
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar), self.w.hod_cse)

    def test_scheduled_handover_switches_hod_on_the_right_day(self):
        HODAssignment.objects.filter(department=self.w.cse).update(end_date=d(4))
        HODAssignment.objects.create(department=self.w.cse, user=self.w.other_sup, start_date=d(5))
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar, on=d(4)), self.w.hod_cse)
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar, on=d(5)), self.w.other_sup)

    def test_expired_or_future_doaa_and_director(self):
        OfficeHolder.objects.filter(office="DOAA").update(end_date=d(-1))
        self.blocked("DOAA")
        OfficeHolder.objects.filter(office="DOAA").update(end_date=None)
        OfficeHolder.objects.filter(office="DIRECTOR").update(start_date=d(2))
        self.blocked("Director")
        OfficeHolder.objects.filter(office="DIRECTOR").update(start_date=d(-2))
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))

    def test_inactive_flag_still_respected(self):
        OfficeHolder.objects.filter(office="DIRECTOR").update(is_active=False)
        self.assertIsNone(routing.resolve_stage_user("DIRECTOR", self.w.scholar))

    def test_hod_whose_term_ended_cannot_decide_pending_application(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        hod_step = advance(app, 1)
        self.assertEqual(hod_step.assigned_to, self.w.hod_cse)
        HODAssignment.objects.filter(department=self.w.cse).update(end_date=d(-1))
        with self.assertRaises(WorkflowError) as ctx:
            decide(hod_step.pk, self.w.hod_cse, "RECOMMEND")
        self.assertIn("term", str(ctx.exception))
        self.client.force_login(self.w.admin)
        r = self.client.get(reverse("adminpanel:overview"))
        self.assertContains(r, "whose term has ended")

    def test_expired_hod_loses_department_visibility(self):
        app = self.w.submit(self.w.scholar_ece, self.w.casual, d(1), d(1))
        self.client.force_login(self.w.hod_ece)
        url = reverse("leaves:application_detail", args=[app.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        HODAssignment.objects.filter(department=self.w.ece).update(end_date=d(-1))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_admin_can_schedule_future_hod_without_ending_current_term_today(self):
        self.client.force_login(self.w.admin)
        r = self.client.post(reverse("adminpanel:crud_create", args=["hods"]), {
            "department": self.w.cse.pk, "user": self.w.other_sup.pk, "start_date": d(10).isoformat(),
            "is_active": "on"})
        self.assertRedirects(r, reverse("adminpanel:crud_list", args=["hods"]))
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar), self.w.hod_cse)
        self.assertEqual(HODAssignment.objects.get(user=self.w.hod_cse).end_date, d(9))
        self.assertEqual(routing.resolve_stage_user("HOD", self.w.scholar, on=d(10)), self.w.other_sup)

    def test_admin_form_rejects_overlap_with_later_term(self):
        HODAssignment.objects.create(department=self.w.cse, user=self.w.other_sup, start_date=d(30))
        HODAssignment.objects.filter(user=self.w.hod_cse).update(end_date=d(29))
        self.client.force_login(self.w.admin)
        r = self.client.post(reverse("adminpanel:crud_create", args=["hods"]), {
            "department": self.w.cse.pk, "user": self.w.sup_cse.pk, "start_date": d(20).isoformat(),
            "end_date": d(40).isoformat(), "is_active": "on"})
        self.assertContains(r, "Overlaps")

    def test_full_workflows_still_complete(self):
        regular = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        ta = self.w.submit(self.w.ta1, self.w.ta_leave, d(3), d(4), substitute=self.w.ta2)
        for app, first in ((regular, self.w.sup_cse), (ta, self.w.fic)):
            chain = [first, self.w.hod_cse, self.w.doaa, self.w.director]
            for i, user in enumerate(chain):
                s = app.steps.get(status="PENDING")
                self.assertEqual(s.assigned_to, user)
                decide(s.pk, user, "APPROVE" if i == 3 else "RECOMMEND")
            app.refresh_from_db()
            self.assertEqual(app.status, LeaveApplication.Status.APPROVED)
