from django.test import TestCase

from accounts.models import HODAssignment
from leaves.models import ApplicationEvent, ApprovalStep
from leaves.services.workflow import (ApplicationInvalid, WorkflowError, decide, reassign_current_step, withdraw)
from notifications.models import Notification

from .factory import World, d


class RouteTests(TestCase):
    def setUp(self):
        self.w = World()

    def stages(self, app):
        return [(s.stage, s.status) for s in app.steps.order_by("sequence")]

    def test_regular_route_is_supervisor_hod_doaa_director(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        self.assertEqual([s for s, _ in self.stages(app)], ["SUPERVISOR", "HOD", "DOAA", "DIRECTOR"])
        self.assertEqual(app.route.code, "REGULAR")
        first = app.steps.get(sequence=1)
        self.assertEqual((first.status, first.assigned_to), ("PENDING", self.w.sup_cse))
        self.assertTrue(all(s.status == "WAITING" for s in app.steps.exclude(sequence=1)))
        self.assertEqual(app.status_label, "Awaiting Supervisor")

    def test_ta_scholar_route_uses_faculty_in_charge(self):
        app = self.w.submit(self.w.ta1, self.w.casual, d(1), d(2))
        self.assertEqual([s for s, _ in self.stages(app)], ["FACULTY_INCHARGE", "HOD", "DOAA", "DIRECTOR"])
        self.assertEqual(app.steps.get(sequence=1).assigned_to, self.w.fic)
        self.assertEqual(app.status_label, "Awaiting Faculty In-charge")

    def test_hod_is_chosen_by_scholar_department(self):
        cse = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        ece = self.w.submit(self.w.scholar_ece, self.w.casual, d(1), d(1))
        for app, hod in ((cse, self.w.hod_cse), (ece, self.w.hod_ece)):
            step = app.steps.get(status="PENDING")
            decide(step.pk, step.assigned_to, "RECOMMEND")
            self.assertEqual(app.steps.get(stage="HOD").assigned_to, hod)

    def test_full_sequential_approval_and_notifications(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        self.assertTrue(Notification.objects.filter(recipient=self.w.sup_cse, kind="ACTION").exists())
        expected = [(self.w.sup_cse, "RECOMMEND"), (self.w.hod_cse, "RECOMMEND"), (self.w.doaa, "RECOMMEND"),
                    (self.w.director, "APPROVE")]
        for user, action in expected:
            step = app.steps.get(status="PENDING")
            self.assertEqual(step.assigned_to, user)
            decide(step.pk, user, action, "ok")
        app.refresh_from_db()
        self.assertEqual(app.status, "APPROVED")
        self.assertIsNotNone(app.decided_at)
        self.assertEqual(list(app.steps.values_list("status", flat=True)),
                         ["RECOMMENDED", "RECOMMENDED", "RECOMMENDED", "APPROVED"])
        for user in (self.w.hod_cse, self.w.doaa, self.w.director):
            self.assertTrue(Notification.objects.filter(recipient=user, kind="ACTION").exists())
        self.assertTrue(Notification.objects.filter(recipient=self.w.scholar, kind="SUCCESS").exists())
        actions = list(app.events.values_list("action", flat=True))
        self.assertEqual(actions, ["SUBMITTED", "RECOMMENDED", "RECOMMENDED", "RECOMMENDED", "APPROVED"])
        # every decision records approver, role, timestamp and comments
        for step in app.steps.all():
            self.assertIsNotNone(step.acted_by)
            self.assertIsNotNone(step.acted_at)
            self.assertEqual(step.comments, "ok")

    def test_later_approver_cannot_act_before_their_stage(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        current = app.steps.get(status="PENDING")
        doaa_step = app.steps.get(stage="DOAA")
        for user in (self.w.doaa, self.w.director, self.w.hod_cse):
            with self.assertRaises(WorkflowError):
                decide(current.pk, user, "RECOMMEND")
        with self.assertRaises(WorkflowError):
            decide(doaa_step.pk, self.w.doaa, "RECOMMEND")
        current.refresh_from_db()
        self.assertEqual(current.status, "PENDING")

    def test_unrelated_faculty_cannot_approve(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        step = app.steps.get(status="PENDING")
        with self.assertRaises(WorkflowError):
            decide(step.pk, self.w.other_sup, "RECOMMEND")
        with self.assertRaises(WorkflowError):
            decide(step.pk, self.w.scholar, "RECOMMEND")

    def test_duplicate_decision_is_prevented(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        step = app.steps.get(status="PENDING")
        decide(step.pk, self.w.sup_cse, "RECOMMEND")
        with self.assertRaises(WorkflowError):
            decide(step.pk, self.w.sup_cse, "RECOMMEND")
        self.assertEqual(app.events.filter(action="RECOMMENDED").count(), 1)

    def test_rejection_needs_reason(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        step = app.steps.get(status="PENDING")
        with self.assertRaises(WorkflowError):
            decide(step.pk, self.w.sup_cse, "REJECT", "  ")
        decide(step.pk, self.w.sup_cse, "REJECT", "Conflicts with seminar")
        step.refresh_from_db()
        self.assertEqual(step.comments, "Conflicts with seminar")

    def test_rejection_at_each_stage_ends_workflow(self):
        for reject_at in range(4):
            app = self.w.submit(self.w.scholar, self.w.casual, d(1 + reject_at * 3), d(1 + reject_at * 3))
            for i in range(reject_at):
                s = app.steps.get(status="PENDING")
                decide(s.pk, s.assigned_to, "RECOMMEND")
            s = app.steps.get(status="PENDING")
            decide(s.pk, s.assigned_to, "REJECT", f"Rejected at stage {reject_at + 1}")
            app.refresh_from_db()
            self.assertEqual(app.status, "REJECTED")
            self.assertFalse(app.steps.filter(status__in=["PENDING", "WAITING"]).exists())
            self.assertEqual(app.steps.filter(status="NOT_REACHED").count(), 3 - reject_at)
            with self.assertRaises(WorkflowError):
                decide(s.pk, s.assigned_to, "APPROVE")

    def test_only_final_stage_can_approve_and_final_cannot_recommend(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        s = app.steps.get(status="PENDING")
        with self.assertRaises(WorkflowError):
            decide(s.pk, self.w.sup_cse, "APPROVE")
        for _ in range(3):
            s = app.steps.get(status="PENDING")
            decide(s.pk, s.assigned_to, "RECOMMEND")
        s = app.steps.get(status="PENDING")
        self.assertTrue(s.is_final)
        with self.assertRaises(WorkflowError):
            decide(s.pk, self.w.director, "RECOMMEND")

    def test_deactivated_approver_cannot_act_and_admin_can_reassign(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        step = app.steps.get(status="PENDING")
        self.w.sup_cse.is_active = False
        self.w.sup_cse.save()
        with self.assertRaises(WorkflowError):
            decide(step.pk, self.w.sup_cse, "RECOMMEND")
        with self.assertRaises(WorkflowError):
            reassign_current_step(app.pk, self.w.other_sup, self.w.admin, "")
        reassign_current_step(app.pk, self.w.other_sup, self.w.admin, "Supervisor on sabbatical")
        decide(step.pk, self.w.other_sup, "RECOMMEND")
        self.assertTrue(app.events.filter(action=ApplicationEvent.Action.REASSIGNED).exists())

    def test_missing_hod_blocks_submission_with_clear_message(self):
        HODAssignment.objects.filter(department=self.w.cse).update(is_active=False)
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        self.assertIn("Head of Department", " ".join(ctx.exception.errors))

    def test_hod_removed_mid_flight_leaves_stage_unassigned_and_alerts_admin(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(1))
        HODAssignment.objects.filter(department=self.w.cse).update(is_active=False)
        s = app.steps.get(status="PENDING")
        decide(s.pk, self.w.sup_cse, "RECOMMEND")
        hod_step = app.steps.get(stage="HOD")
        self.assertEqual(hod_step.status, "PENDING")
        self.assertIsNone(hod_step.assigned_to)
        self.assertTrue(Notification.objects.filter(recipient=self.w.admin, kind="WARNING").exists())
        # Another department's HOD is not acceptable; the admin must first appoint a CSE HOD.
        with self.assertRaises(WorkflowError):
            reassign_current_step(app.pk, self.w.hod_ece, self.w.admin, "Acting HOD")
        HODAssignment.objects.create(department=self.w.cse, user=self.w.other_sup, start_date=d(0))
        reassign_current_step(app.pk, self.w.other_sup, self.w.admin, "Acting HOD appointed")
        decide(hod_step.pk, self.w.other_sup, "RECOMMEND")

    def test_withdraw_only_by_owner_and_only_while_pending(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        with self.assertRaises(WorkflowError):
            withdraw(app.pk, self.w.scholar_ece)
        withdraw(app.pk, self.w.scholar, "No longer needed")
        app.refresh_from_db()
        self.assertEqual(app.status, "WITHDRAWN")
        self.assertFalse(app.steps.filter(status="PENDING").exists())
        with self.assertRaises(WorkflowError):
            withdraw(app.pk, self.w.scholar)

    def test_route_change_does_not_affect_in_flight_applications(self):
        from leaves.models import WorkflowRoute, WorkflowStage
        app = self.w.submit(self.w.scholar, self.w.casual, d(1), d(2))
        route = WorkflowRoute.objects.get(code="REGULAR")
        route.stages.all().delete()
        for i, st in enumerate(["SUPERVISOR", "DIRECTOR"], 1):
            WorkflowStage.objects.create(route=route, order=i, stage=st)
        self.assertEqual(app.steps.count(), 4)
        new = self.w.submit(self.w.scholar, self.w.casual, d(5), d(5))
        self.assertEqual(new.steps.count(), 2)


class ValidationTests(TestCase):
    def setUp(self):
        self.w = World()

    def errors(self, scholar, category, start, end, **extra):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(scholar, category, start, end, **extra)
        return " ".join(ctx.exception.errors)

    def test_end_before_start(self):
        self.assertIn("cannot be before", self.errors(self.w.scholar, self.w.lwp, d(5), d(3)))

    def test_past_start_rejected_unless_backdating_allowed(self):
        self.assertIn("cannot start in the past", self.errors(self.w.scholar, self.w.casual, d(-3), d(-1)))
        app = self.w.submit(self.w.scholar, self.w.medical, d(-3), d(-1))  # medical allows backdating
        self.assertEqual(app.total_days, 3)

    def test_overlapping_pending_or_approved_application(self):
        self.w.submit(self.w.scholar, self.w.casual, d(5), d(8))
        self.assertIn("overlap", self.errors(self.w.scholar, self.w.lwp, d(7), d(9)))

    def test_overlap_allowed_after_rejection(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(5), d(8))
        s = app.steps.get(status="PENDING")
        decide(s.pk, self.w.sup_cse, "REJECT", "Choose other dates")
        self.w.submit(self.w.scholar, self.w.lwp, d(7), d(9))

    def test_reason_is_required(self):
        self.assertIn("reason", self.errors(self.w.scholar, self.w.lwp, d(1), d(1), reason="short"))

    def test_medical_requires_document(self):
        self.assertIn("Medical certificate", self.errors(self.w.scholar, self.w.medical, d(1), d(1), files=[]))

    def test_odl_requires_event_details(self):
        from leaves.services.workflow import LeaveRequestData, submit_application
        data = LeaveRequestData(category=self.w.odl, start_date=d(1), end_date=d(2), reason="Conference talk please")
        with self.assertRaises(ApplicationInvalid) as ctx:
            submit_application(self.w.scholar, data)
        self.assertIn("event name", " ".join(ctx.exception.errors))

    def test_max_days_per_application(self):
        self.w.lwp.max_days_per_application = 3
        self.w.lwp.save()
        self.assertIn("at most 3 days", self.errors(self.w.scholar, self.w.lwp, d(1), d(5)))

    def test_scholar_without_supervisor_cannot_submit(self):
        p = self.w.scholar.profile
        p.supervisor = None
        p.save()
        self.assertIn("thesis supervisor", self.errors(self.w.scholar, self.w.lwp, d(1), d(1)))

    def test_non_scholar_cannot_submit(self):
        self.assertIn("Only active PhD scholars", self.errors(self.w.sup_cse, self.w.lwp, d(1), d(1)))

    def test_inactive_category(self):
        self.w.special.is_active = False
        self.w.special.save()
        self.assertIn("available leave category", self.errors(self.w.scholar, self.w.special, d(1), d(1)))
