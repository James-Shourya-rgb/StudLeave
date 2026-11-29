from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from audit.services import record as audit
from core.permissions import (applications_visible_to, can_view_application, hod_departments, holds_office, is_admin,
                              role_of, role_required)

from . import pdf
from .forms import DecisionForm, LeaveApplicationForm, WithdrawForm
from .models import (STAGE_SHORT, ApprovalStep, LeaveApplication, LeaveCategory, LeaveDocument, LedgerEntry, Semester,
                     Stage)
from .services import balance as balance_svc
from .services import routing
from .services.workflow import (ApplicationInvalid, LeaveRequestData, WorkflowError, allowed_actions, can_act, decide,
                                eligible_substitutes, submit_application, withdraw)

APPROVER_ROLE_LIST = (Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR)


def _app_queryset():
    return (LeaveApplication.objects.select_related("scholar__profile__department", "category", "route",
                                                    "ta_assignment__course", "substitute")
            .prefetch_related(Prefetch("steps", queryset=ApprovalStep.objects.select_related("assigned_to", "acted_by"))))


def eligible_categories(scholar):
    qs = LeaveCategory.objects.filter(is_active=True)
    if not scholar.profile.is_ta_scholar or not routing.active_ta_assignments(scholar).exists():
        qs = qs.filter(ta_only=False)
    return qs


def balance_cards(scholar, semester):
    cards = []
    if semester is None:
        return cards
    for cat in LeaveCategory.objects.filter(is_active=True, quota_per_semester__isnull=False):
        bal = balance_svc.semester_balance(scholar, cat, semester)
        pct_used = 0
        if bal.entitlement > 0:
            pct_used = min(100, round(100 * bal.used / bal.entitlement))
        pct_reserved = 0 if bal.entitlement <= 0 else min(100 - pct_used, round(100 * bal.reserved / bal.entitlement))
        cards.append({"category": cat, "bal": bal, "pct_used": pct_used, "pct_reserved": pct_reserved})
    return cards


def days_by_category(scholar, semester):
    """Approved / pending days per category inside one semester (for non-quota categories too)."""
    rows = {}
    if semester is None:
        return rows
    apps = LeaveApplication.objects.filter(scholar=scholar, start_date__lte=semester.end_date,
                                           end_date__gte=semester.start_date,
                                           status__in=["APPROVED", "PENDING"]).select_related("category")
    for app in apps:
        a, b = max(app.start_date, semester.start_date), min(app.end_date, semester.end_date)
        d = (b - a).days + 1
        entry = rows.setdefault(app.category, {"approved": 0, "pending": 0})
        entry["approved" if app.status == "APPROVED" else "pending"] += d
    return rows


# ---------------------------------------------------------------------------
# Scholar pages
# ---------------------------------------------------------------------------
@role_required(Role.SCHOLAR)
def scholar_dashboard(request):
    user = request.user
    semester = balance_svc.active_semester()
    apps = list(_app_queryset().filter(scholar=user)[:50])
    in_review = [a for a in apps if a.status == "PENDING"]
    context = {
        "semester": semester,
        "cards": balance_cards(user, semester),
        "category_days": days_by_category(user, semester),
        "in_review": in_review,
        "recent": apps[:6],
        "counts": {
            "total": len(apps),
            "approved": sum(a.status == "APPROVED" for a in apps),
            "pending": len(in_review),
            "rejected": sum(a.status == "REJECTED" for a in apps),
        },
        "ta_assignments": routing.active_ta_assignments(user) if user.profile.is_ta_scholar else [],
    }
    return render(request, "leaves/scholar_dashboard.html", context)


@role_required(Role.SCHOLAR)
def apply(request):
    user = request.user
    categories = list(eligible_categories(user))
    assignments = list(routing.active_ta_assignments(user)) if user.profile.is_ta_scholar else []
    form = LeaveApplicationForm(request.POST or None, request.FILES or None, scholar=user,
                                initial={"category": request.GET.get("category")})
    errors = []
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        data = LeaveRequestData(
            category=cd["category"], start_date=cd["start_date"], end_date=cd["end_date"], reason=cd["reason"],
            contact_phone=cd["contact_phone"], address_during_leave=cd["address_during_leave"],
            event_name=cd["event_name"], event_organizer=cd["event_organizer"], event_venue=cd["event_venue"],
            event_purpose=cd["event_purpose"],
            ta_assignment=cd["ta_assignment"] if cd["category"].ta_only else None,
            substitute=cd["substitute"] if cd["category"].ta_only else None,
            files=cd["documents"], file_description=cd["document_description"])
        try:
            app = submit_application(user, data, request=request)
        except ApplicationInvalid as exc:
            errors = exc.errors
        else:
            messages.success(request, f"Application {app.reference} submitted. You can follow its progress below.")
            return redirect("leaves:application_detail", pk=app.pk)
    elif request.method == "POST":
        errors = ["Please correct the highlighted fields."]
    substitutes = {a.pk: [{"id": u.pk, "name": u.get_full_name()} for u in eligible_substitutes(a)] for a in assignments}
    category_meta = {str(c.pk): {"name": c.name, "requires_document": c.requires_document,
                                 "document_label": c.document_label or "A supporting document",
                                 "requires_event_details": c.requires_event_details, "ta_only": c.ta_only,
                                 "allow_backdated": c.allow_backdated, "policy_note": c.policy_note,
                                 "description": c.description} for c in categories}
    return render(request, "leaves/apply.html", {
        "form": form, "categories": categories, "errors": errors, "assignments": assignments,
        "category_meta": category_meta,
        "selected_category": str(form["category"].value() or ""),
        "substitutes": substitutes, "today": timezone.localdate(),
        "semester": balance_svc.active_semester(),
    })


@role_required(Role.SCHOLAR)
def balance_preview(request):
    """JSON used by the apply form to show days, balance before/after and the approval route."""
    user = request.user
    try:
        category = eligible_categories(user).get(pk=request.GET.get("category"))
    except (LeaveCategory.DoesNotExist, ValueError):
        return JsonResponse({"ok": False, "error": "Choose a leave category."})
    assignment = None
    if category.ta_only:
        assignment = routing.active_ta_assignments(user).filter(pk=request.GET.get("ta_assignment") or 0).first() \
            or routing.primary_ta_assignment(user)
    route, stages = routing.preview_route(user, category, assignment if category.ta_only else None)
    payload = {"ok": True, "route": [{"stage": STAGE_SHORT[s], "name": u.get_full_name() if u else None}
                                     for s, u in stages], "tracks_balance": category.tracks_balance}
    try:
        start = date.fromisoformat(request.GET.get("start", ""))
        end = date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        return JsonResponse(payload)
    if end < start:
        payload.update({"ok": False, "error": "End date is before start date."})
        return JsonResponse(payload)
    payload["days"] = LeaveApplication.count_days(start, end)
    portions, errors = balance_svc.check_request(user, category, start, end)
    payload["portions"] = []
    for sem, days in portions:
        entry = {"semester": str(sem), "days": days}
        if category.tracks_balance:
            bal = balance_svc.semester_balance(user, category, sem)
            entry.update({"available_before": bal.available, "available_after": bal.available - days})
        payload["portions"].append(entry)
    payload["warnings"] = errors
    if category.ta_only and assignment is not None and not assignment.covers(start, end):
        end_txt = f" to {assignment.end_date:%d %b %Y}" if assignment.end_date else ""
        payload["warnings"].append(f"Your {assignment.course.code} TA assignment runs from "
                                   f"{assignment.start_date:%d %b %Y}{end_txt}; TA Leave must fall inside it.")
    clash = LeaveApplication.objects.filter(scholar=user, status__in=["PENDING", "APPROVED"],
                                            start_date__lte=end, end_date__gte=start).first()
    if clash:
        payload["warnings"].append(f"Overlaps your {clash.get_status_display().lower()} application {clash.reference}.")
    return JsonResponse(payload)


@role_required(Role.SCHOLAR)
def my_applications(request):
    qs = _app_queryset().filter(scholar=request.user)
    status = request.GET.get("status", "")
    category = request.GET.get("category", "")
    if status in LeaveApplication.Status.values:
        qs = qs.filter(status=status)
    if category.isdigit():
        qs = qs.filter(category_id=category)
    page = Paginator(qs, 15).get_page(request.GET.get("page"))
    return render(request, "leaves/my_applications.html", {
        "page": page, "status": status, "category": category,
        "categories": LeaveCategory.objects.filter(applications__scholar=request.user).distinct(),
        "statuses": LeaveApplication.Status.choices,
    })


@role_required(Role.SCHOLAR)
def my_balance(request):
    user = request.user
    semesters = list(Semester.objects.select_related("academic_year").order_by("-start_date"))
    selected = None
    sem_id = request.GET.get("semester")
    if sem_id and sem_id.isdigit():
        selected = next((s for s in semesters if s.pk == int(sem_id)), None)
    selected = selected or balance_svc.active_semester()
    sections = []
    if selected:
        for cat in LeaveCategory.objects.filter(quota_per_semester__isnull=False):
            bal, entries = balance_svc.scholar_balance_summary(user, cat, selected)
            sections.append({"category": cat, "bal": bal, "entries": entries})
    return render(request, "leaves/balance.html", {
        "semesters": semesters, "selected": selected, "sections": sections,
        "category_days": days_by_category(user, selected),
    })


# ---------------------------------------------------------------------------
# Approver workspace
# ---------------------------------------------------------------------------
ROLE_GUIDANCE = {
    Role.SUPERVISOR: ("Thesis Supervisor",
                      "Review leave requests from the scholars you supervise. Recommend to send a request to the "
                      "Head of Department, or reject it with a reason."),
    Role.FACULTY_INCHARGE: ("Faculty In-charge",
                            "Review requests from your Teaching Assistants. Check that the named substitute TA can "
                            "cover the course duties before recommending."),
    Role.HOD: ("Head of Department",
               "Review requests from scholars of your department after the supervisor or Faculty In-charge has "
               "recommended them."),
    Role.DOAA: ("Dean of Academic Affairs",
                "Review requests that the department has recommended. You can search and filter all applications."),
    Role.DIRECTOR: ("Director",
                    "You give the final decision. Approving a request completes the workflow and updates the "
                    "scholar's leave balance."),
}


@role_required(*APPROVER_ROLE_LIST)
def review_dashboard(request):
    user = request.user
    role = role_of(user)
    title, guidance = ROLE_GUIDANCE[role]
    pending_steps = list(ApprovalStep.objects.filter(assigned_to=user, status=ApprovalStep.Status.PENDING,
                                                     application__status="PENDING")
                         .select_related("application__scholar__profile__department", "application__category",
                                         "application__substitute", "application__ta_assignment__course")
                         .order_by("activated_at"))
    for step in pending_steps:
        step.waiting_days = (timezone.now() - step.activated_at).days if step.activated_at else 0
        step.prior = [s for s in step.application.steps.select_related("acted_by").all() if s.is_decided]
    decided = (ApprovalStep.objects.filter(acted_by=user).select_related("application__scholar", "application__category")
               .order_by("-acted_at")[:10])
    scope = applications_visible_to(user)
    tab = request.GET.get("tab", "pending")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    category = request.GET.get("category", "")
    scope_list = _app_queryset().filter(pk__in=scope.values("pk"))
    if q:
        scope_list = scope_list.filter(Q(reference__icontains=q) | Q(scholar__first_name__icontains=q) |
                                       Q(scholar__last_name__icontains=q) | Q(scholar__profile__roll_number__icontains=q))
    if status in LeaveApplication.Status.values:
        scope_list = scope_list.filter(status=status)
    if category.isdigit():
        scope_list = scope_list.filter(category_id=category)
    page = Paginator(scope_list, 15).get_page(request.GET.get("page"))
    stats = {
        "pending": len(pending_steps),
        "decided_30": ApprovalStep.objects.filter(acted_by=user, acted_at__gte=timezone.now() - timedelta(days=30)).count(),
        "in_scope": scope.count(),
        "in_review": scope.filter(status="PENDING").count(),
    }
    departments = []
    if role == Role.HOD:
        from accounts.models import Department
        departments = Department.objects.filter(pk__in=hod_departments(user))
    return render(request, "leaves/review_dashboard.html", {
        "role_title": title, "guidance": guidance, "pending_steps": pending_steps, "decided": decided,
        "page": page, "tab": tab, "q": q, "status": status, "category": category, "stats": stats,
        "statuses": LeaveApplication.Status.choices, "categories": LeaveCategory.objects.all(),
        "departments": departments, "is_final_authority": role == Role.DIRECTOR,
        "institution_wide": holds_office(user), "show_substitute": role == Role.FACULTY_INCHARGE,
    })


# ---------------------------------------------------------------------------
# Shared application pages
# ---------------------------------------------------------------------------
def _get_visible_app(request, pk):
    app = get_object_or_404(_app_queryset().prefetch_related("documents", "events__actor"), pk=pk)
    if not can_view_application(request.user, app):
        audit(request.user, "access.denied", f"Tried to open application {app.reference}", app, request=request)
        raise PermissionDenied("You do not have access to this application.")
    return app


@login_required
def application_detail(request, pk):
    app = _get_visible_app(request, pk)
    steps = list(app.steps.all())
    current = next((s for s in steps if s.status == ApprovalStep.Status.PENDING), None)
    user_can_act = current is not None and can_act(request.user, current)
    snapshot = None
    if request.user.pk != app.scholar_id:
        semester = balance_svc.semester_for(app.start_date) or balance_svc.active_semester()
        snapshot = {"semester": semester, "cards": balance_cards(app.scholar, semester),
                    "category_days": days_by_category(app.scholar, semester)}
    is_owner = app.scholar_id == request.user.pk
    from core.models import PortalSettings
    return render(request, "leaves/application_detail.html", {
        "app": app, "steps": steps, "current": current, "can_act": user_can_act,
        "actions": allowed_actions(current) if user_can_act else [],
        "events": app.events.all(), "documents": app.documents.all(), "snapshot": snapshot,
        "is_owner": is_owner,
        "can_withdraw": is_owner and app.status == "PENDING" and PortalSettings.load().allow_withdrawal,
        "ledger": LedgerEntry.objects.filter(application=app).select_related("semester") if (is_owner or is_admin(request.user)) else [],
        "decision_form": DecisionForm(),
    })


@login_required
@require_POST
def decide_view(request, pk):
    app = _get_visible_app(request, pk)
    form = DecisionForm(request.POST)
    step_id = request.POST.get("step")
    if not form.is_valid() or not (step_id or "").isdigit():
        messages.error(request, "Please choose a decision.")
        return redirect("leaves:application_detail", pk=pk)
    step = get_object_or_404(ApprovalStep, pk=int(step_id), application=app)
    try:
        decide(step.pk, request.user, form.cleaned_data["action"], form.cleaned_data["comments"], request=request)
    except WorkflowError as exc:
        messages.error(request, str(exc))
        return redirect("leaves:application_detail", pk=pk)
    verb = {"RECOMMEND": "recommended and forwarded", "APPROVE": "approved", "REJECT": "rejected"}[form.cleaned_data["action"]]
    messages.success(request, f"Application {app.reference} {verb}. Thank you — the scholar has been notified.")
    return redirect("leaves:review")


@login_required
@require_POST
def withdraw_view(request, pk):
    app = _get_visible_app(request, pk)
    form = WithdrawForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    try:
        withdraw(app.pk, request.user, reason, request=request)
    except WorkflowError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Application {app.reference} withdrawn. Any reserved days were released.")
    return redirect("leaves:application_detail", pk=pk)


@login_required
def application_pdf(request, pk):
    app = _get_visible_app(request, pk)
    audit(request.user, "document.pdf", f"Downloaded PDF of {app.reference}", app, request=request)
    content = pdf.application_pdf(app)
    response = FileResponse(iter([content]), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{app.reference}.pdf"'
    return response


@login_required
def document_download(request, pk, doc_id):
    app = _get_visible_app(request, pk)
    doc = get_object_or_404(LeaveDocument, pk=doc_id, application=app)
    try:
        handle = doc.file.open("rb")
    except FileNotFoundError:
        raise Http404("The file is missing from storage.")
    audit(request.user, "document.download", f"Opened {doc.original_name} on {app.reference}", app, request=request)
    response = FileResponse(handle, content_type=doc.content_type, as_attachment=request.GET.get("inline") != "1",
                            filename=doc.original_name)
    response["X-Content-Type-Options"] = "nosniff"
    return response
