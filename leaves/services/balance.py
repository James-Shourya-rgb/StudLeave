"""Leave accounting.

Balances are never stored as a single editable number. Every figure is
derived from configuration (category quota, carry-forward rule) and the
append-only LedgerEntry table:

    entitlement = quota + carry_forward + manual adjustments
    used        = sum(DEDUCT)
    reserved    = sum(RESERVE) + sum(RELEASE)      (RELEASE rows are negative)
    available   = entitlement - used - reserved

Carry-forward is computed live from the previous semester of the SAME academic
year, so a late rejection in Semester 1 correctly increases Semester 2's
balance, and a new academic year always starts from the plain quota.
"""
from dataclasses import dataclass, field
from datetime import date

from django.db.models import Sum

from ..models import LedgerEntry, Semester


@dataclass
class Balance:
    semester: Semester
    quota: int = 0
    carry_forward: int = 0
    carry_from: Semester | None = None
    adjustments: int = 0
    used: int = 0
    reserved: int = 0
    hypothetical: int = 0
    notes: list = field(default_factory=list)

    @property
    def entitlement(self):
        return self.quota + self.carry_forward + self.adjustments

    @property
    def available(self):
        return self.entitlement - self.used - self.reserved - self.hypothetical


def semesters_overlapping(start, end):
    return list(Semester.objects.filter(start_date__lte=end, end_date__gte=start)
                .select_related("academic_year").order_by("start_date"))


def split_by_semester(start, end):
    """Return ([(semester, days), ...], uncovered_days) for an inclusive date range."""
    portions = []
    covered = 0
    for sem in semesters_overlapping(start, end):
        a, b = max(start, sem.start_date), min(end, sem.end_date)
        days = (b - a).days + 1
        portions.append((sem, days))
        covered += days
    total = (end - start).days + 1
    return portions, total - covered


def semester_for(day=None):
    day = day or date.today()
    return Semester.objects.filter(start_date__lte=day, end_date__gte=day).select_related("academic_year").first()


def active_semester(today=None):
    return (Semester.objects.filter(is_active=True).select_related("academic_year").first()
            or semester_for(today))


def _ledger_sums(scholar, category, semester):
    rows = (LedgerEntry.objects.filter(scholar=scholar, category=category, semester=semester)
            .values("entry_type").annotate(total=Sum("days")))
    sums = {r["entry_type"]: r["total"] or 0 for r in rows}
    return sums


def semester_balance(scholar, category, semester, extra=None):
    """Balance of one quota-tracked category in one semester.

    ``extra`` maps semester ids to additional hypothetical reserved days and is
    used to test whether a new request would make any balance negative.
    """
    extra = extra or {}
    bal = Balance(semester=semester)
    if not category.tracks_balance:
        return bal
    bal.quota = category.quota_per_semester or 0
    enrolled = getattr(getattr(scholar, "profile", None), "enrollment_date", None)
    if enrolled and semester.end_date < enrolled:
        bal.quota = 0  # no entitlement for semesters that ended before the scholar joined
        bal.notes.append("Semester ended before enrolment.")
    sums = _ledger_sums(scholar, category, semester)
    bal.adjustments = sums.get(LedgerEntry.Type.ADJUST, 0)
    bal.used = sums.get(LedgerEntry.Type.DEDUCT, 0)
    bal.reserved = sums.get(LedgerEntry.Type.RESERVE, 0) + sums.get(LedgerEntry.Type.RELEASE, 0)
    bal.hypothetical = extra.get(semester.pk, 0)
    if category.carry_forward_within_year:
        previous = (Semester.objects.filter(academic_year_id=semester.academic_year_id,
                                            term_number__lt=semester.term_number)
                    .order_by("-term_number").first())
        if previous:
            prev_bal = semester_balance(scholar, category, previous, extra)
            carry = max(0, prev_bal.available)
            if category.carry_forward_cap is not None:
                carry = min(carry, category.carry_forward_cap)
            bal.carry_forward = carry
            bal.carry_from = previous
    return bal


def check_request(scholar, category, start, end):
    """Validate a new request against the balance. Returns (portions, errors)."""
    errors = []
    portions, uncovered = split_by_semester(start, end)
    if not category.tracks_balance:
        return portions, errors
    if uncovered:
        errors.append("Some of the selected dates are outside every configured academic semester, so the "
                      f"{category.name} balance cannot be calculated. Please contact the administrator.")
        return portions, errors
    extra = {sem.pk: days for sem, days in portions}
    if category.allow_negative_balance:
        return portions, errors
    # Check the requested semesters and every later semester of the same academic
    # year, because consuming Semester 1 days also reduces Semester 2's carry-forward.
    year_ids = {sem.academic_year_id for sem, _ in portions}
    first_start = portions[0][0].start_date
    to_check = Semester.objects.filter(academic_year_id__in=year_ids, start_date__gte=first_start).order_by("start_date")
    for sem in to_check:
        bal = semester_balance(scholar, category, sem, extra)
        if bal.available < 0:
            requested_here = extra.get(sem.pk, 0)
            if requested_here:
                have = bal.available + requested_here
                errors.append(f"Not enough {category.name} balance in {sem}: you asked for {requested_here} "
                              f"day(s) but only {max(have, 0)} day(s) are available after pending requests.")
            else:
                errors.append(f"This request would leave a negative {category.name} balance in {sem}, because "
                              "days already booked there depend on the balance carried forward.")
    return portions, errors


def scholar_balance_summary(scholar, category, semester):
    """Balance plus the records that explain it (for transparent display)."""
    bal = semester_balance(scholar, category, semester)
    entries = (LedgerEntry.objects.filter(scholar=scholar, category=category, semester=semester)
               .select_related("application", "created_by").order_by("created_at", "id"))
    return bal, list(entries)
