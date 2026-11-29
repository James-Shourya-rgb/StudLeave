"""Report builders. Each returns (columns, rows) where rows are lists of plain strings/numbers."""
from collections import defaultdict
from datetime import date

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.utils import timezone

from accounts.models import Department, Role
from leaves.models import ApprovalStep, LeaveApplication, LeaveCategory, Semester
from leaves.services import balance as balance_svc
from ta.models import TAAssignment

User = get_user_model()

REPORTS = {
    "scholars": ("Scholar-wise leave report", "Applications and approved days for each scholar."),
    "departments": ("Department-wise report", "Workload and outcomes per department."),
    "categories": ("Leave category report", "How each leave category is being used."),
    "pending": ("Pending applications", "Everything still in review, with the current approver."),
    "decisions": ("Approved & rejected applications", "Final outcomes with decision details."),
    "ta": ("TA assignment report", "Teaching assistants, Faculty In-charge and substitute arrangements."),
    "balances": ("Leave balance report", "Casual/Personal balances for a semester, derived from the leave ledger."),
}


def _d(value):
    return value.strftime("%d %b %Y") if value else ""


def filtered_applications(params):
    qs = LeaveApplication.objects.select_related("scholar__profile__department", "category")
    if params.get("department"):
        qs = qs.filter(scholar__profile__department_id=params["department"])
    if params.get("category"):
        qs = qs.filter(category_id=params["category"])
    if params.get("date_from"):
        qs = qs.filter(end_date__gte=params["date_from"])
    if params.get("date_to"):
        qs = qs.filter(start_date__lte=params["date_to"])
    return qs


def build(key, params):
    return globals()[f"_report_{key.replace('-', '_')}"](params)


def _report_scholars(params):
    cats = list(LeaveCategory.objects.filter(is_active=True))
    apps = filtered_applications(params)
    scholars = User.objects.filter(profile__role=Role.SCHOLAR).select_related("profile__department").order_by("first_name")
    if params.get("department"):
        scholars = scholars.filter(profile__department_id=params["department"])
    approved_days = defaultdict(int)
    counts = defaultdict(lambda: defaultdict(int))
    for a in apps:
        counts[a.scholar_id][a.status] += 1
        if a.status == "APPROVED":
            approved_days[(a.scholar_id, a.category_id)] += a.total_days
    cols = ["Scholar", "Roll no.", "Department", "TA", "Applications", "Pending", "Rejected"] + \
           [f"{c.short_name or c.name} days" for c in cats]
    rows = []
    for s in scholars:
        c = counts[s.pk]
        rows.append([s.get_full_name(), s.profile.roll_number, str(s.profile.department or ""),
                     "Yes" if s.profile.is_ta_scholar else "No", sum(c.values()), c["PENDING"], c["REJECTED"]] +
                    [approved_days[(s.pk, cat.pk)] for cat in cats])
    return cols, rows


def _report_departments(params):
    apps = filtered_applications(params)
    cols = ["Department", "HOD", "Scholars", "Applications", "Pending", "Approved", "Rejected", "Approved days"]
    rows = []
    for d in Department.objects.all():
        da = apps.filter(scholar__profile__department=d)
        agg = da.aggregate(total=Count("id"), pending=Count("id", filter=Q(status="PENDING")),
                           approved=Count("id", filter=Q(status="APPROVED")),
                           rejected=Count("id", filter=Q(status="REJECTED")),
                           days=Sum("total_days", filter=Q(status="APPROVED")))
        hod = d.current_hod
        rows.append([d.name, hod.get_full_name() if hod else "Not assigned",
                     d.members.filter(role=Role.SCHOLAR).count(), agg["total"], agg["pending"], agg["approved"],
                     agg["rejected"], agg["days"] or 0])
    return cols, rows


def _report_categories(params):
    apps = filtered_applications(params)
    cols = ["Category", "Applications", "Pending", "Approved", "Rejected", "Withdrawn", "Approved days", "Quota rule"]
    rows = []
    for c in LeaveCategory.objects.all():
        ca = apps.filter(category=c)
        agg = ca.aggregate(total=Count("id"), pending=Count("id", filter=Q(status="PENDING")),
                           approved=Count("id", filter=Q(status="APPROVED")),
                           rejected=Count("id", filter=Q(status="REJECTED")),
                           withdrawn=Count("id", filter=Q(status="WITHDRAWN")),
                           days=Sum("total_days", filter=Q(status="APPROVED")))
        rule = f"{c.quota_per_semester} days/semester" if c.tracks_balance else "No quota"
        rows.append([c.name, agg["total"], agg["pending"], agg["approved"], agg["rejected"], agg["withdrawn"],
                     agg["days"] or 0, rule])
    return cols, rows


def _report_pending(params):
    apps = filtered_applications(params).filter(status="PENDING").prefetch_related("steps__assigned_to")
    cols = ["Reference", "Scholar", "Department", "Category", "From", "To", "Days", "Current stage", "Approver",
            "Waiting since"]
    rows = []
    for a in apps.order_by("submitted_at"):
        step = next((s for s in a.steps.all() if s.status == "PENDING"), None)
        rows.append([a.reference, a.scholar.get_full_name(), str(a.scholar.profile.department or ""), a.category.name,
                     _d(a.start_date), _d(a.end_date), a.total_days, step.stage_short if step else "",
                     step.assigned_to.get_full_name() if step and step.assigned_to else "UNASSIGNED",
                     _d(timezone.localtime(step.activated_at)) if step and step.activated_at else ""])
    return cols, rows


def _report_decisions(params):
    apps = filtered_applications(params).filter(status__in=["APPROVED", "REJECTED"]).prefetch_related("steps__acted_by")
    if params.get("status") in ("APPROVED", "REJECTED"):
        apps = apps.filter(status=params["status"])
    cols = ["Reference", "Scholar", "Department", "Category", "From", "To", "Days", "Outcome", "Decided by",
            "Decided on", "Remarks"]
    rows = []
    for a in apps.order_by("-decided_at"):
        last = [s for s in a.steps.all() if s.status in ("APPROVED", "REJECTED")]
        s = last[-1] if last else None
        rows.append([a.reference, a.scholar.get_full_name(), str(a.scholar.profile.department or ""), a.category.name,
                     _d(a.start_date), _d(a.end_date), a.total_days, a.get_status_display(),
                     f"{s.acted_by.get_full_name()} ({s.stage_short})" if s and s.acted_by else "",
                     _d(timezone.localtime(a.decided_at)) if a.decided_at else "", s.comments if s else ""])
    return cols, rows


def _report_ta(params):
    qs = TAAssignment.objects.select_related("scholar__profile__department", "course", "faculty_in_charge") \
        .prefetch_related("eligible_substitutes")
    if params.get("department"):
        qs = qs.filter(scholar__profile__department_id=params["department"])
    cols = ["Scholar", "Department", "Course", "Faculty In-charge", "Eligible substitutes", "Primary", "Period",
            "Approved TA Leave days"]
    rows = []
    for t in qs:
        days = LeaveApplication.objects.filter(scholar=t.scholar, ta_assignment=t, status="APPROVED",
                                               category__ta_only=True).aggregate(d=Sum("total_days"))["d"] or 0
        rows.append([t.scholar.get_full_name(), str(t.scholar.profile.department or ""), str(t.course),
                     t.faculty_in_charge.get_full_name(), ", ".join(u.get_full_name() for u in t.eligible_substitutes.all()) or "—",
                     "Yes" if t.is_primary else "No",
                     f"{_d(t.start_date)} – {_d(t.end_date) or 'ongoing'}" + ("" if t.is_active else " (inactive)"), days])
    return cols, rows


def _report_balances(params):
    semester = None
    if params.get("semester"):
        semester = Semester.objects.filter(pk=params["semester"]).first()
    semester = semester or balance_svc.active_semester()
    cols = ["Scholar", "Roll no.", "Department", "Category", "Semester", "Quota", "Carried forward", "Adjustments",
            "Used (approved)", "Reserved (pending)", "Available"]
    rows = []
    if not semester:
        return cols, rows
    scholars = User.objects.filter(profile__role=Role.SCHOLAR).select_related("profile__department").order_by("first_name")
    if params.get("department"):
        scholars = scholars.filter(profile__department_id=params["department"])
    cats = LeaveCategory.objects.filter(quota_per_semester__isnull=False)
    if params.get("category"):
        cats = cats.filter(pk=params["category"])
    for s in scholars:
        for c in cats:
            b = balance_svc.semester_balance(s, c, semester)
            rows.append([s.get_full_name(), s.profile.roll_number, str(s.profile.department or ""), c.name, str(semester),
                         b.quota, b.carry_forward, b.adjustments, b.used, b.reserved, b.available])
    return cols, rows
