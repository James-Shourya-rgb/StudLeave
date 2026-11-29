from django.test import TestCase

from leaves.models import LeaveApplication, LedgerEntry
from leaves.services import balance as bal
from leaves.services.workflow import ApplicationInvalid, WorkflowError, adjust_balance, decide, withdraw

from .factory import World, d


def approve_all(app):
    while True:
        app.refresh_from_db()
        step = app.steps.filter(status="PENDING").first()
        if step is None:
            return app
        decide(step.pk, step.assigned_to, "APPROVE" if step.is_final else "RECOMMEND")


class DayCountingTests(TestCase):
    def test_inclusive_single_day(self):
        self.assertEqual(LeaveApplication.count_days(d(1), d(1)), 1)

    def test_inclusive_range_and_weekends_count(self):
        from datetime import date
        # Friday 4 Dec 2026 to Monday 7 Dec 2026 = 4 calendar days (Sat & Sun included)
        self.assertEqual(LeaveApplication.count_days(date(2026, 12, 4), date(2026, 12, 7)), 4)

    def test_split_by_semester_counts_each_side(self):
        w = World()
        portions, uncovered = bal.split_by_semester(w.s1.end_date - __import__("datetime").timedelta(days=2),
                                                    w.s2.start_date + __import__("datetime").timedelta(days=1))
        self.assertEqual(uncovered, 0)
        self.assertEqual([(s.pk, n) for s, n in portions], [(w.s1.pk, 3), (w.s2.pk, 2)])


class BalanceTests(TestCase):
    def setUp(self):
        self.w = World()

    def balance(self, sem=None, user=None):
        return bal.semester_balance(user or self.w.scholar, self.w.casual, sem or self.w.s1)

    def test_fresh_balance_is_quota(self):
        b = self.balance()
        self.assertEqual((b.quota, b.used, b.reserved, b.available), (15, 0, 0, 15))

    def test_pending_application_reserves_days(self):
        self.w.submit(self.w.scholar, self.w.casual, d(5), d(7))
        b = self.balance()
        self.assertEqual((b.reserved, b.used, b.available), (3, 0, 12))

    def test_rejection_releases_reservation(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(5), d(7))
        step = app.steps.get(status="PENDING")
        decide(step.pk, self.w.sup_cse, "REJECT", "Not now, please reschedule.")
        b = self.balance()
        self.assertEqual((b.reserved, b.used, b.available), (0, 0, 15))
        self.assertEqual(LedgerEntry.objects.filter(application=app, entry_type="RELEASE").get().days, -3)

    def test_withdrawal_releases_reservation(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(5), d(7))
        withdraw(app.pk, self.w.scholar, "Plans changed")
        self.assertEqual(self.balance().available, 15)

    def test_deducted_only_after_director_approval(self):
        app = self.w.submit(self.w.scholar, self.w.casual, d(5), d(9))
        for expected_stage in ["SUPERVISOR", "HOD", "DOAA"]:
            step = app.steps.get(status="PENDING")
            self.assertEqual(step.stage, expected_stage)
            decide(step.pk, step.assigned_to, "RECOMMEND")
            b = self.balance()
            self.assertEqual((b.used, b.reserved), (0, 5), f"no deduction after {expected_stage}")
        step = app.steps.get(status="PENDING")
        decide(step.pk, self.w.director, "APPROVE")
        b = self.balance()
        self.assertEqual((b.used, b.reserved, b.available), (5, 0, 10))

    def test_odl_does_not_consume_casual_quota(self):
        app = approve_all(self.w.submit(self.w.scholar, self.w.odl, d(5), d(9)))
        self.assertEqual(app.status, "APPROVED")
        self.assertEqual(self.balance().available, 15)
        self.assertFalse(LedgerEntry.objects.filter(application=app).exists())

    def test_medical_lwp_special_and_ta_leave_do_not_consume_casual(self):
        approve_all(self.w.submit(self.w.scholar, self.w.medical, d(1), d(2)))
        approve_all(self.w.submit(self.w.scholar, self.w.lwp, d(3), d(4)))
        approve_all(self.w.submit(self.w.scholar, self.w.special, d(10), d(11)))
        approve_all(self.w.submit(self.w.ta1, self.w.ta_leave, d(5), d(6), substitute=self.w.ta2))
        self.assertEqual(self.balance().available, 15)
        self.assertEqual(self.balance(user=self.w.ta1).available, 15)

    def test_carry_forward_into_second_semester_same_year(self):
        approve_all(self.w.submit(self.w.scholar, self.w.casual, d(5), d(8)))  # 4 days in S1
        b2 = self.balance(self.w.s2)
        self.assertEqual(b2.carry_forward, 11)
        self.assertEqual(b2.carry_from, self.w.s1)
        self.assertEqual(b2.available, 26)

    def test_pending_in_first_semester_reduces_carry(self):
        self.w.submit(self.w.scholar, self.w.casual, d(5), d(6))
        self.assertEqual(self.balance(self.w.s2).carry_forward, 13)

    def test_balance_resets_for_new_academic_year(self):
        approve_all(self.w.submit(self.w.scholar, self.w.casual, d(5), d(8)))
        b = self.balance(self.w.ay2_s1)
        self.assertEqual((b.carry_forward, b.available), (0, 15))

    def test_carry_forward_cap(self):
        self.w.casual.carry_forward_cap = 5
        self.w.casual.save()
        self.assertEqual(self.balance(self.w.s2).carry_forward, 5)

    def test_semester_boundary_application_is_split(self):
        start = self.w.s1.end_date - __import__("datetime").timedelta(days=1)
        end = self.w.s2.start_date + __import__("datetime").timedelta(days=2)
        app = self.w.submit(self.w.scholar, self.w.casual, start, end)
        reserves = {e.semester_id: e.days for e in LedgerEntry.objects.filter(application=app, entry_type="RESERVE")}
        self.assertEqual(reserves, {self.w.s1.pk: 2, self.w.s2.pk: 3})
        approve_all(app)
        self.assertEqual(self.balance(self.w.s1).used, 2)
        self.assertEqual(self.balance(self.w.s2).used, 3)

    def test_insufficient_balance_is_rejected(self):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.scholar, self.w.casual, d(1), d(16))
        self.assertIn("Not enough", " ".join(ctx.exception.errors))

    def test_exact_balance_is_allowed_and_then_exhausted(self):
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(15))
        self.assertEqual(self.balance().available, 0)
        with self.assertRaises(ApplicationInvalid):
            self.w.submit(self.w.scholar, self.w.casual, d(20), d(20))

    def test_first_semester_use_cannot_break_second_semester_bookings(self):
        # Book S2 using the carried-forward balance (15 + 15 = 30 available).
        s2_start = self.w.s2.start_date
        self.w.submit(self.w.scholar, self.w.casual, s2_start, s2_start + __import__("datetime").timedelta(days=24))
        # Now S2 needs 10 carried days, so S1 may only spend 5 more.
        with self.assertRaises(ApplicationInvalid):
            self.w.submit(self.w.scholar, self.w.casual, d(1), d(6))
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(5))

    def test_dates_outside_semesters_are_blocked_for_quota_category(self):
        with self.assertRaises(ApplicationInvalid) as ctx:
            self.w.submit(self.w.scholar, self.w.casual, d(700), d(701))
        self.assertIn("outside every configured academic semester", " ".join(ctx.exception.errors))

    def test_manual_adjustment_requires_reason_and_is_traceable(self):
        with self.assertRaises(WorkflowError):
            adjust_balance(self.w.scholar, self.w.casual, self.w.s1, 2, "", self.w.admin)
        adjust_balance(self.w.scholar, self.w.casual, self.w.s1, 2, "Compensatory credit", self.w.admin)
        b = self.balance()
        self.assertEqual((b.adjustments, b.available), (2, 17))
        entry = LedgerEntry.objects.get(entry_type="ADJUST")
        self.assertEqual((entry.created_by, entry.reason), (self.w.admin, "Compensatory credit"))

    def test_negative_adjustment_cannot_make_balance_negative(self):
        with self.assertRaises(WorkflowError):
            adjust_balance(self.w.scholar, self.w.casual, self.w.s1, -16, "Correction", self.w.admin)
        adjust_balance(self.w.scholar, self.w.casual, self.w.s1, -5, "Correction", self.w.admin)
        self.assertEqual(self.balance().available, 10)

    def test_non_quota_category_cannot_be_adjusted(self):
        with self.assertRaises(WorkflowError):
            adjust_balance(self.w.scholar, self.w.odl, self.w.s1, 2, "x", self.w.admin)

    def test_no_entitlement_before_enrolment(self):
        p = self.w.scholar.profile
        p.enrollment_date = self.w.s1.start_date
        p.save()
        self.assertEqual(self.balance(self.w.ay0_s2).quota, 0)
        self.assertEqual(self.balance(self.w.s1).quota, 15)

    def test_allow_negative_policy(self):
        self.w.casual.allow_negative_balance = True
        self.w.casual.save()
        self.w.submit(self.w.scholar, self.w.casual, d(1), d(20))
        self.assertEqual(self.balance().available, -5)
