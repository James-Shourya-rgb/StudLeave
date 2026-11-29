import csv
from datetime import date

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import Department, HODAssignment, OfficeHolder, Profile, Role
from audit.models import AuditLog
from audit.services import record as audit
from core.models import PortalSettings
from core.permissions import admin_required
from leaves import pdf
from leaves.models import (ApprovalStep, LeaveApplication, LeaveCategory, LedgerEntry, Semester, Stage, WorkflowRoute,
                           WorkflowStage)
from leaves.services import balance as balance_svc
from leaves.services.workflow import WorkflowError, adjust_balance, reassign_current_step, reassignment_rule
from ta.models import TAAssignment

from . import reports
from .crud import SECTIONS
from .forms import (AdjustmentForm, PasswordResetForm, PortalSettingsForm, ReassignForm, RouteStagesForm,
                    SupervisorAssignForm, UserAccountForm, faculty_users)

User = get_user_model()


def _changed(form):
    return {"changed_fields": list(getattr(form, "changed_data", []))}


def _steps_with_expired_term():
    """Pending HOD/DOAA/Director steps whose assignee no longer holds the post today."""
    from leaves.services.routing import still_holds_stage
    steps = (ApprovalStep.objects.filter(status="PENDING", application__status="PENDING", assigned_to__isnull=False,
                                         stage__in=[Stage.HOD, Stage.DOAA, Stage.DIRECTOR])
             .select_related("assigned_to", "application__scholar__profile"))
    return [s for s in steps if not still_holds_stage(s.stage, s.assigned_to, s.application.scholar)]


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
@admin_required
def overview(request):
    scholars = User.objects.filter(profile__role=Role.SCHOLAR)
    warnings = []
    today = timezone.localdate()
    soon = today + timezone.timedelta(days=30)
    for d in Department.objects.filter(is_active=True):
        if d.current_hod is None and d.members.filter(role=Role.SCHOLAR).exists():
            warnings.append((f"{d.name} has scholars but no HOD whose term is current.", "adminpanel:crud_list", "hods"))
    for office in OfficeHolder.Office:
        if not OfficeHolder.objects.effective(today).filter(office=office).exists():
            warnings.append((f"No {office.label} whose term is current is configured.", "adminpanel:crud_list", "offices"))
    ending = list(HODAssignment.objects.effective(today).filter(end_date__lte=soon).select_related("department", "user")) + \
        list(OfficeHolder.objects.effective(today).filter(end_date__lte=soon).select_related("user"))
    for a in ending:
        post = f"HOD of {a.department}" if isinstance(a, HODAssignment) else a.get_office_display()
        nxt = (HODAssignment.objects.filter(department=a.department) if isinstance(a, HODAssignment)
               else OfficeHolder.objects.filter(office=a.office)).effective(a.end_date + timezone.timedelta(days=1))
        if not nxt.exists():
            warnings.append((f"{a.user.get_full_name()}'s term as {post} ends on {a.end_date:%d %b %Y} and no successor "
                             "is scheduled.", "adminpanel:crud_list", "hods" if isinstance(a, HODAssignment) else "offices"))
    no_sup = scholars.filter(is_active=True, profile__supervisor__isnull=True).count()
    if no_sup:
        warnings.append((f"{no_sup} active scholar(s) have no thesis supervisor.", "adminpanel:supervisors", None))
    ta_missing = scholars.filter(is_active=True, profile__is_ta_scholar=True).exclude(
        ta_assignments__is_active=True).count()
    if ta_missing:
        warnings.append((f"{ta_missing} TA scholar(s) have no active TA assignment.", "adminpanel:crud_list", "ta-assignments"))
    unassigned = ApprovalStep.objects.filter(status="PENDING", assigned_to__isnull=True, application__status="PENDING").count()
    if unassigned:
        warnings.append((f"{unassigned} application(s) are waiting for an approver to be assigned.",
                         "adminpanel:applications", None))
    inactive_holders = ApprovalStep.objects.filter(status="PENDING", assigned_to__is_active=False).count()
    if inactive_holders:
        warnings.append((f"{inactive_holders} application(s) are assigned to a deactivated approver.",
                         "adminpanel:applications", None))
    stale = len(_steps_with_expired_term())
    if stale:
        warnings.append((f"{stale} application(s) are with an HOD/DOAA/Director whose term has ended.",
                         "adminpanel:applications", None))
    if not balance_svc.active_semester():
        warnings.append(("No active semester is configured.", "adminpanel:crud_list", "semesters"))

    apps = LeaveApplication.objects.all()
    stats = {
        "scholars": scholars.filter(is_active=True).count(),
        "ta_scholars": scholars.filter(is_active=True, profile__is_ta_scholar=True).count(),
        "faculty": User.objects.filter(is_active=True, profile__role__in=[Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD,
                                                                          Role.DOAA, Role.DIRECTOR]).count(),
        "departments": Department.objects.filter(is_active=True).count(),
        "pending": apps.filter(status="PENDING").count(),
        "approved": apps.filter(status="APPROVED").count(),
        "rejected": apps.filter(status="REJECTED").count(),
        "total": apps.count(),
    }
    stage_counts = (ApprovalStep.objects.filter(status="PENDING", application__status="PENDING")
                    .values("stage").annotate(n=Count("id")))
    stage_map = {r["stage"]: r["n"] for r in stage_counts}
    pipeline = [(label, stage_map.get(value, 0)) for value, label in Stage.choices]
    by_category = (LeaveApplication.objects.values("category__name", "category__color")
                   .annotate(n=Count("id")).order_by("-n"))
    return render(request, "adminpanel/overview.html", {
        "stats": stats, "warnings": warnings, "pipeline": pipeline, "by_category": by_category,
        "pipeline_max": max([n for _, n in pipeline] + [1]),
        "recent": LeaveApplication.objects.select_related("scholar", "category").prefetch_related("steps")[:8],
        "semester": balance_svc.active_semester(),
        "recent_audit": AuditLog.objects.select_related("actor")[:6],
    })


# ---------------------------------------------------------------------------
# Users, scholars and faculty
# ---------------------------------------------------------------------------
def _user_rows(qs):
    return qs.select_related("profile__department", "profile__supervisor").order_by("first_name", "last_name")


@admin_required
def users(request, audience="all"):
    qs = User.objects.all()
    titles = {"all": ("User accounts", "Create, edit, activate or deactivate any portal account."),
              "scholars": ("Scholar profiles", "PhD scholars, their department, supervisor and TA status."),
              "faculty": ("Faculty & authorities", "Supervisors, Faculty In-charge, HODs, DOAA and Director.")}
    if audience == "scholars":
        qs = qs.filter(profile__role=Role.SCHOLAR)
    elif audience == "faculty":
        qs = qs.filter(profile__role__in=[Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR])
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    dept = request.GET.get("department", "")
    state = request.GET.get("state", "")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q) |
                       Q(email__icontains=q) | Q(profile__roll_number__icontains=q))
    if role in Role.values:
        qs = qs.filter(profile__role=role)
    if dept.isdigit():
        qs = qs.filter(profile__department_id=dept)
    if state in ("active", "inactive"):
        qs = qs.filter(is_active=(state == "active"))
    if request.GET.get("ta") == "1":
        qs = qs.filter(profile__is_ta_scholar=True)
    qs = _user_rows(qs).annotate(n_scholars=Count("supervised_scholars", distinct=True))
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    hod_map = {h.user_id: h.department for h in HODAssignment.objects.effective().select_related("department")}
    fic_map = {}
    for t in TAAssignment.objects.filter(is_active=True).select_related("course"):
        fic_map.setdefault(t.faculty_in_charge_id, set()).add(t.course.code)
    for u in page:
        u.hod_of = hod_map.get(u.pk)
        u.fic_of = ", ".join(sorted(fic_map.get(u.pk, [])))
    title, intro = titles[audience]
    return render(request, "adminpanel/users.html", {
        "page": page, "audience": audience, "title": title, "intro": intro, "q": q, "role": role,
        "department": dept, "state": state, "roles": Role.choices, "departments": Department.objects.all(),
    })


@admin_required
def user_create(request):
    initial = {"role": request.GET.get("role", Role.SCHOLAR), "is_active": True, "programme": "Ph.D."}
    form = UserAccountForm(request.POST or None, initial=None if request.POST else initial)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        audit(request.user, "user.created", f"Created account {user.username} ({user.profile.get_role_display()})",
              user, request=request)
        messages.success(request, f"Account {user.username} created.")
        return redirect("adminpanel:user_edit", pk=user.pk)
    return render(request, "adminpanel/user_form.html", {"form": form, "creating": True})


@admin_required
def user_edit(request, pk):
    target = get_object_or_404(User.objects.select_related("profile"), pk=pk)
    form = UserAccountForm(request.POST or None, instance=target)
    if request.method == "POST" and form.is_valid():
        was_active = target.is_active
        form.save()
        audit(request.user, "user.updated", f"Updated account {target.username}", target, _changed(form), request=request)
        if was_active and not target.is_active:
            _warn_pending_steps(request, target)
        messages.success(request, "Changes saved.")
        return redirect("adminpanel:user_edit", pk=target.pk)
    pending = ApprovalStep.objects.filter(assigned_to=target, status="PENDING", application__status="PENDING") \
        .select_related("application")
    return render(request, "adminpanel/user_form.html", {
        "form": form, "creating": False, "target": target, "pending_steps": pending,
        "password_form": PasswordResetForm(user=target),
        "ta_assignments": TAAssignment.objects.filter(scholar=target).select_related("course", "faculty_in_charge"),
        "applications": LeaveApplication.objects.filter(scholar=target).select_related("category")[:10],
    })


def _warn_pending_steps(request, target):
    n = ApprovalStep.objects.filter(assigned_to=target, status="PENDING", application__status="PENDING").count()
    if n:
        messages.warning(request, f"{target.get_full_name()} still has {n} application(s) awaiting their decision. "
                                  "Reassign them from Leave applications so scholars are not blocked.")


@admin_required
@require_POST
def user_toggle(request, pk):
    target = get_object_or_404(User, pk=pk)
    if target == request.user:
        messages.error(request, "You cannot deactivate your own account.")
        return redirect("adminpanel:user_edit", pk=pk)
    target.is_active = not target.is_active
    target.save(update_fields=["is_active"])
    audit(request.user, "user.activated" if target.is_active else "user.deactivated",
          f"{'Activated' if target.is_active else 'Deactivated'} account {target.username}", target, request=request)
    messages.success(request, f"{target.get_full_name() or target.username} is now "
                              f"{'active' if target.is_active else 'inactive'}.")
    if not target.is_active:
        _warn_pending_steps(request, target)
    back = request.POST.get("back", "")
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        return redirect(back)
    return redirect("adminpanel:users")


@admin_required
@require_POST
def user_password(request, pk):
    target = get_object_or_404(User, pk=pk)
    form = PasswordResetForm(request.POST, user=target)
    if form.is_valid():
        target.set_password(form.cleaned_data["new_password"])
        target.save(update_fields=["password"])
        audit(request.user, "user.password_reset", f"Reset password of {target.username}", target, request=request)
        messages.success(request, "Password updated. Share it with the user through a secure channel.")
    else:
        messages.error(request, " ".join(form.errors.get("new_password", ["Invalid password."])))
    return redirect("adminpanel:user_edit", pk=pk)


@admin_required
def supervisors(request):
    if request.method == "POST":
        form = SupervisorAssignForm(request.POST)
        if form.is_valid():
            scholar, sup = form.cleaned_data["scholar"], form.cleaned_data["supervisor"]
            if sup.pk == scholar.pk:
                messages.error(request, "A scholar cannot supervise themselves.")
            else:
                old = scholar.profile.supervisor
                scholar.profile.supervisor = sup
                scholar.profile.save(update_fields=["supervisor"])
                audit(request.user, "assignment.supervisor",
                      f"Supervisor of {scholar.get_full_name()} set to {sup.get_full_name()}", scholar.profile,
                      {"from": old.get_full_name() if old else None}, request=request)
                messages.success(request, f"{sup.get_full_name()} now supervises {scholar.get_full_name()}. "
                                          "Applications already in review keep their current approver.")
        else:
            messages.error(request, "Choose a scholar and a faculty supervisor.")
        return redirect(request.get_full_path())
    qs = User.objects.filter(profile__role=Role.SCHOLAR).select_related("profile__department", "profile__supervisor")
    dept = request.GET.get("department", "")
    if dept.isdigit():
        qs = qs.filter(profile__department_id=dept)
    if request.GET.get("missing") == "1":
        qs = qs.filter(profile__supervisor__isnull=True)
    return render(request, "adminpanel/supervisors.html", {
        "scholars": qs.order_by("first_name"), "faculty": faculty_users(), "departments": Department.objects.all(),
        "department": dept, "missing": request.GET.get("missing") == "1",
    })


# ---------------------------------------------------------------------------
# Generic sections
# ---------------------------------------------------------------------------
def _section(key):
    section = SECTIONS.get(key)
    if section is None:
        raise Http404
    return section


@admin_required
def crud_list(request, key):
    section = _section(key)
    qs = section.get_queryset()
    term = request.GET.get("q", "").strip()
    qs = section.apply_search(qs, term)
    active_filters = {}
    for param, _label, _choices, fn in section.filters:
        value = request.GET.get(param, "")
        if value:
            qs = fn(qs, value)
            active_filters[param] = value
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    rows = [{"obj": o, "cells": [(label, fn(o)) for label, fn in section.columns]} for o in page]
    return render(request, "adminpanel/crud_list.html", {
        "section": section, "rows": rows, "page": page, "q": term, "active_filters": active_filters,
        "sections": SECTIONS,
    })


@admin_required
def crud_form(request, key, pk=None):
    section = _section(key)
    obj = get_object_or_404(section.model, pk=pk) if pk else None
    form = section.form(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                saved = form.save()
        except Exception as exc:  # integrity problems are reported, never shown as a 500
            from django.db import IntegrityError
            if not isinstance(exc, IntegrityError):
                raise
            messages.error(request, "This change conflicts with an existing record. Please review the values.")
        else:
            audit(request.user, f"{key}.{'updated' if obj else 'created'}",
                  f"{'Updated' if obj else 'Created'} {section.singular}: {saved}", saved, _changed(form), request=request)
            messages.success(request, f"{section.singular.capitalize()} saved.")
            return redirect("adminpanel:crud_list", key=key)
    return render(request, "adminpanel/crud_form.html", {"section": section, "form": form, "obj": obj})


@admin_required
@require_POST
def crud_toggle(request, key, pk):
    section = _section(key)
    obj = get_object_or_404(section.model, pk=pk)
    if not section.toggle or not hasattr(obj, "is_active"):
        raise Http404
    if not obj.is_active and isinstance(obj, (HODAssignment, OfficeHolder, TAAssignment)):
        # Re-activating must not create overlapping active periods.
        if isinstance(obj, HODAssignment):
            peers = HODAssignment.objects.filter(department=obj.department)
        elif isinstance(obj, OfficeHolder):
            peers = OfficeHolder.objects.filter(office=obj.office)
        else:
            peers = TAAssignment.objects.filter(scholar=obj.scholar, course=obj.course)
        if peers.exclude(pk=obj.pk).overlapping(obj.start_date, obj.end_date).exists():
            messages.error(request, "Another active record overlaps this period. Edit the dates before re-activating.")
            return redirect("adminpanel:crud_list", key=key)
    obj.is_active = not obj.is_active
    update = ["is_active"]
    today = timezone.localdate()
    if (hasattr(obj, "end_date") and not obj.is_active and not getattr(obj, "end_date", None)
            and getattr(obj, "start_date", today) <= today):
        obj.end_date = today
        update.append("end_date")
    obj.save(update_fields=update)
    audit(request.user, f"{key}.{'activated' if obj.is_active else 'deactivated'}",
          f"{'Activated' if obj.is_active else 'Deactivated'} {section.singular}: {obj}", obj, request=request)
    messages.success(request, f"{section.singular.capitalize()} {'activated' if obj.is_active else 'deactivated'}.")
    return redirect("adminpanel:crud_list", key=key)


# ---------------------------------------------------------------------------
# Workflow routes
# ---------------------------------------------------------------------------
@admin_required
def routes(request):
    route_objs = list(WorkflowRoute.objects.prefetch_related("stages"))
    if request.method == "POST":
        route = get_object_or_404(WorkflowRoute, pk=request.POST.get("route"))
        form = RouteStagesForm(request.POST)
        if form.is_valid():
            stages = form.cleaned_data["stages"]
            with transaction.atomic():
                old = route.stage_list
                route.stages.all().delete()
                for i, st in enumerate(stages, start=1):
                    WorkflowStage.objects.create(route=route, order=i, stage=st)
            audit(request.user, "workflow.route_changed", f"Changed {route.name}: {' → '.join(stages)}", route,
                  {"from": old, "to": stages}, request=request)
            messages.success(request, f"{route.name} updated. Applications already submitted keep their original route.")
        else:
            messages.error(request, " ".join(form.errors.get("stages", ["Invalid route."])))
        return redirect("adminpanel:routes")
    return render(request, "adminpanel/routes.html", {"routes": route_objs, "all_stages": Stage.choices})


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
@admin_required
def applications(request):
    qs = (LeaveApplication.objects.select_related("scholar__profile__department", "category")
          .prefetch_related(Prefetch("steps", queryset=ApprovalStep.objects.select_related("assigned_to"))))
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    category = request.GET.get("category", "")
    dept = request.GET.get("department", "")
    attention = request.GET.get("attention") == "1"
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(scholar__first_name__icontains=q) |
                       Q(scholar__last_name__icontains=q) | Q(scholar__profile__roll_number__icontains=q))
    if status in LeaveApplication.Status.values:
        qs = qs.filter(status=status)
    if category.isdigit():
        qs = qs.filter(category_id=category)
    if dept.isdigit():
        qs = qs.filter(scholar__profile__department_id=dept)
    if attention:
        stale_ids = [s.application_id for s in _steps_with_expired_term()]
        qs = qs.filter(Q(steps__status="PENDING", steps__assigned_to__isnull=True) |
                       Q(steps__status="PENDING", steps__assigned_to__is_active=False) | Q(pk__in=stale_ids),
                       status="PENDING").distinct()
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "adminpanel/applications.html", {
        "page": page, "q": q, "status": status, "category": category, "department": dept, "attention": attention,
        "statuses": LeaveApplication.Status.choices, "categories": LeaveCategory.objects.all(),
        "departments": Department.objects.all(),
    })


@admin_required
def application_detail(request, pk):
    app = get_object_or_404(LeaveApplication.objects.select_related("scholar__profile", "category"), pk=pk)
    current = app.steps.filter(status="PENDING").select_related("assigned_to", "application__scholar__profile").first()
    form = ReassignForm(request.POST or None, step=current)
    if request.method == "POST" and current is not None:
        if form.is_valid():
            try:
                reassign_current_step(app.pk, form.cleaned_data["approver"], request.user, form.cleaned_data["reason"],
                                      request=request)
            except WorkflowError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Approver reassigned and notified.")
                return redirect("adminpanel:application_detail", pk=pk)
        else:
            messages.error(request, "Choose an approver and give a reason.")
    return render(request, "adminpanel/application_admin.html", {
        "app": app, "form": form, "steps": app.steps.select_related("assigned_to", "acted_by"),
        "current": current,
        "current_term_ended": bool(current and current.assigned_to and current in _steps_with_expired_term()),
        "reassign_rule": reassignment_rule(current.stage, app.scholar) if current else "",
        "ledger": LedgerEntry.objects.filter(application=app).select_related("semester", "created_by"),
        "audit_entries": AuditLog.objects.filter(object_type="LeaveApplication", object_id=str(app.pk))[:20],
    })


# ---------------------------------------------------------------------------
# Balances
# ---------------------------------------------------------------------------
@admin_required
def balances(request):
    semester = None
    sem_id = request.GET.get("semester", "")
    if sem_id.isdigit():
        semester = Semester.objects.filter(pk=sem_id).select_related("academic_year").first()
    semester = semester or balance_svc.active_semester()
    category = LeaveCategory.objects.filter(quota_per_semester__isnull=False).order_by("sort_order").first()
    scholars = User.objects.filter(profile__role=Role.SCHOLAR).select_related("profile__department").order_by("first_name")
    q = request.GET.get("q", "").strip()
    if q:
        scholars = scholars.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) |
                                   Q(profile__roll_number__icontains=q))
    rows = []
    if semester and category:
        for s in scholars:
            rows.append((s, balance_svc.semester_balance(s, category, semester)))
    return render(request, "adminpanel/balances.html", {
        "rows": rows, "semester": semester, "category": category, "q": q,
        "semesters": Semester.objects.select_related("academic_year").order_by("-start_date"),
    })


@admin_required
def balance_detail(request, user_id):
    scholar = get_object_or_404(User.objects.select_related("profile"), pk=user_id, profile__role=Role.SCHOLAR)
    semester = balance_svc.active_semester()
    form = AdjustmentForm(request.POST or None, initial={"semester": semester.pk if semester else None})
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        try:
            adjust_balance(scholar, cd["category"], cd["semester"], cd["days"], cd["reason"], request.user,
                           request=request)
        except WorkflowError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Adjustment recorded in the leave ledger.")
            return redirect("adminpanel:balance_detail", user_id=scholar.pk)
    sections = []
    for sem in Semester.objects.select_related("academic_year").order_by("-start_date"):
        for cat in LeaveCategory.objects.filter(quota_per_semester__isnull=False):
            bal, entries = balance_svc.scholar_balance_summary(scholar, cat, sem)
            sections.append({"semester": sem, "category": cat, "bal": bal, "entries": entries})
    return render(request, "adminpanel/balance_detail.html", {"scholar": scholar, "form": form, "sections": sections})


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _report_params(request):
    params = {}
    for key in ("department", "category", "semester"):
        value = request.GET.get(key, "")
        if value.isdigit():
            params[key] = int(value)
    for key in ("date_from", "date_to"):
        try:
            params[key] = date.fromisoformat(request.GET.get(key, ""))
        except ValueError:
            pass
    if request.GET.get("status") in ("APPROVED", "REJECTED"):
        params["status"] = request.GET["status"]
    return params


@admin_required
def report_index(request):
    return render(request, "adminpanel/reports.html", {"reports": reports.REPORTS})


@admin_required
def report_view(request, key):
    if key not in reports.REPORTS:
        raise Http404
    title, description = reports.REPORTS[key]
    params = _report_params(request)
    columns, rows = reports.build(key, params)
    fmt = request.GET.get("format", "")
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    if fmt == "csv":
        audit(request.user, "report.export", f"Exported {title} (CSV)", request=request)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="studleave-{key}-{stamp}.csv"'
        response.write("﻿")
        writer = csv.writer(response)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_csv_safe(c) for c in row])
        return response
    if fmt == "pdf":
        audit(request.user, "report.export", f"Exported {title} (PDF)", request=request)
        subtitle = _describe_filters(params)
        content = pdf.table_pdf(title, subtitle, columns, [[str(c) for c in r] for r in rows])
        response = HttpResponse(content, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="studleave-{key}-{stamp}.pdf"'
        return response
    return render(request, "adminpanel/report_view.html", {
        "key": key, "title": title, "description": description, "columns": columns, "rows": rows,
        "departments": Department.objects.all(), "categories": LeaveCategory.objects.all(),
        "semesters": Semester.objects.select_related("academic_year").order_by("-start_date"),
        "params": request.GET, "filters_text": _describe_filters(params),
    })


def _csv_safe(value):
    """Neutralise spreadsheet formula injection in exported text cells."""
    text = str(value)
    if text and text[0] in "=+-@" and not text.lstrip("-").replace(".", "", 1).isdigit():
        return "'" + text
    return value


def _describe_filters(params):
    parts = []
    if "department" in params:
        parts.append(f"Department: {Department.objects.filter(pk=params['department']).first()}")
    if "category" in params:
        parts.append(f"Category: {LeaveCategory.objects.filter(pk=params['category']).first()}")
    if "semester" in params:
        parts.append(f"Semester: {Semester.objects.filter(pk=params['semester']).first()}")
    if "date_from" in params:
        parts.append(f"From {params['date_from']:%d %b %Y}")
    if "date_to" in params:
        parts.append(f"To {params['date_to']:%d %b %Y}")
    if "status" in params:
        parts.append(f"Outcome: {params['status'].title()}")
    return " · ".join(parts) or "All records"


# ---------------------------------------------------------------------------
# Settings and audit log
# ---------------------------------------------------------------------------
@admin_required
def settings_view(request):
    obj = PortalSettings.load()
    form = PortalSettingsForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request.user, "settings.updated", "Updated system settings", obj, _changed(form), request=request)
        messages.success(request, "Settings saved.")
        return redirect("adminpanel:settings")
    return render(request, "adminpanel/settings.html", {"form": form})


@admin_required
def audit_log(request):
    qs = AuditLog.objects.select_related("actor")
    q = request.GET.get("q", "").strip()
    action = request.GET.get("action", "").strip()
    if q:
        qs = qs.filter(Q(summary__icontains=q) | Q(actor_name__icontains=q))
    if action:
        qs = qs.filter(action__startswith=action)
    page = Paginator(qs, 30).get_page(request.GET.get("page"))
    prefixes = sorted({a.split(".")[0] for a in AuditLog.objects.values_list("action", flat=True).distinct()})
    return render(request, "adminpanel/audit.html", {"page": page, "q": q, "action": action, "prefixes": prefixes})
