"""Leave application lifecycle: submit -> sequential decisions -> final outcome.

All state changes go through this module so that validation, ledger entries,
timeline events, notifications and audit records stay consistent no matter
which view (or the seed command) triggers them.
"""
import uuid
from dataclasses import dataclass, field
from datetime import date

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from audit.services import record as audit
from core.models import PortalSettings
from notifications.models import Notification
from notifications.services import notify
from ta.models import TAAssignment

from ..models import (STAGE_SHORT, ApplicationEvent, ApprovalStep, LeaveApplication, LeaveCategory, LeaveDocument,
                      LedgerEntry, Stage)
from . import balance as balance_svc
from . import routing
from .documents import content_type_for, validate_upload

User = get_user_model()


class WorkflowError(Exception):
    """An action that is not allowed in the application's current state."""


class ApplicationInvalid(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class LeaveRequestData:
    category: LeaveCategory
    start_date: date
    end_date: date
    reason: str
    contact_phone: str = ""
    address_during_leave: str = ""
    event_name: str = ""
    event_organizer: str = ""
    event_venue: str = ""
    event_purpose: str = ""
    ta_assignment: TAAssignment | None = None
    substitute: object | None = None
    files: list = field(default_factory=list)
    file_description: str = ""


def _link(app):
    return reverse("leaves:application_detail", args=[app.pk])


def _name(user):
    return user.get_full_name() or user.username if user else "—"


def _admins():
    return User.objects.filter(is_active=True).filter(Q(is_superuser=True) | Q(profile__role=Role.ADMIN))


def overlapping_applications(scholar, start, end, exclude_pk=None):
    qs = LeaveApplication.objects.filter(
        scholar=scholar, status__in=[LeaveApplication.Status.PENDING, LeaveApplication.Status.APPROVED],
        start_date__lte=end, end_date__gte=start)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs


def eligible_substitutes(assignment, start=None, end=None):
    """Configured substitutes who are active TA scholars of the same course.

    With start/end, the substitute's own assignment for that course must be active and
    valid for the WHOLE period (all conditions sit in one filter() so they apply to the
    same TAAssignment row).
    """
    if assignment is None:
        return User.objects.none()
    cond = Q(is_active=True, profile__is_ta_scholar=True, ta_assignments__course_id=assignment.course_id,
             ta_assignments__is_active=True)
    if start is not None and end is not None:
        cond &= Q(ta_assignments__start_date__lte=start) & (
            Q(ta_assignments__end_date__isnull=True) | Q(ta_assignments__end_date__gte=end))
    return (assignment.eligible_substitutes.filter(cond)
            .exclude(pk=assignment.scholar_id).distinct().order_by("first_name", "last_name"))


def _period(a):
    return f"{a.start_date:%d %b %Y} – {a.end_date:%d %b %Y}" if a.end_date else f"from {a.start_date:%d %b %Y}"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def validate_request(scholar, data: LeaveRequestData, as_of=None):
    """Business-rule validation. Returns (errors, context)."""
    as_of = as_of or timezone.localdate()
    errors = []
    ctx = {"portions": [], "route": None, "ta_assignment": None}
    profile = getattr(scholar, "profile", None)
    category = data.category

    if profile is None or profile.role != Role.SCHOLAR or not scholar.is_active:
        return ["Only active PhD scholars can submit leave applications."], ctx
    if category is None or not category.is_active:
        return ["Select an available leave category."], ctx

    # --- TA-only categories: enforced here, not just hidden in the form.
    if category.ta_only:
        if not profile.is_ta_scholar:
            return [f"{category.name} is available only to scholars registered as Teaching Assistants."], ctx
        assignments = list(routing.active_ta_assignments(scholar))
        if not assignments:
            return [f"You have no active TA assignment, so {category.name} cannot be submitted. "
                    "Please contact the administrator."], ctx

    start, end = data.start_date, data.end_date
    if not start or not end:
        errors.append("Enter both the start date and the end date.")
        return errors, ctx
    if end < start:
        errors.append("The end date cannot be before the start date.")
        return errors, ctx
    days = LeaveApplication.count_days(start, end)
    if start < as_of and not category.allow_backdated:
        errors.append(f"{category.name} cannot start in the past. Choose a start date from {as_of:%d %b %Y}.")
    if category.max_days_per_application and days > category.max_days_per_application:
        errors.append(f"{category.name} can be requested for at most {category.max_days_per_application} "
                      f"days per application (you selected {days}).")
    clash = overlapping_applications(scholar, start, end).first()
    if clash:
        errors.append(f"These dates overlap with your {clash.get_status_display().lower()} application "
                      f"{clash.reference} ({clash.start_date:%d %b} – {clash.end_date:%d %b %Y}).")

    if len((data.reason or "").strip()) < 10:
        errors.append("Please describe the reason for leave (at least 10 characters).")

    if category.requires_event_details:
        missing = [label for label, value in [("event name", data.event_name), ("organiser", data.event_organizer),
                                              ("venue", data.event_venue), ("purpose", data.event_purpose)]
                   if not (value or "").strip()]
        if missing:
            errors.append("Please provide the " + ", ".join(missing) + " for this on-duty request.")

    # --- Documents
    cfg = PortalSettings.load()
    files = [f for f in (data.files or []) if f]
    if category.requires_document and not files:
        errors.append(f"{category.document_label or 'A supporting document'} is required for {category.name}.")
    if len(files) > cfg.max_documents_per_application:
        errors.append(f"You can attach at most {cfg.max_documents_per_application} documents.")
    for f in files:
        errors.extend(validate_upload(f, cfg))

    # --- TA arrangement (TA Leave only)
    ta_assignment = None
    if category.ta_only:
        assignment = data.ta_assignment
        if assignment is None:
            covering = [a for a in assignments if a.covers(start, end)]
            candidates = covering or assignments
            if len(candidates) == 1:
                assignment = candidates[0]
        if assignment is None or assignment.pk not in {a.pk for a in assignments}:
            errors.append("Select which of your active TA assignments this leave affects.")
        elif not assignment.covers(start, end):
            errors.append(f"Your TA assignment for {assignment.course.code} is valid {_period(assignment)}. "
                          "TA Leave must fall entirely within the assignment period.")
        else:
            ta_assignment = assignment
            sub = data.substitute
            if sub is None:
                errors.append("Select the substitute TA who will cover your duties.")
            elif not eligible_substitutes(assignment).filter(pk=sub.pk).exists():
                errors.append(f"{_name(sub)} is not an approved substitute for {assignment.course.code}. "
                              "A substitute must be an active TA of the same course.")
            elif not eligible_substitutes(assignment, start, end).filter(pk=sub.pk).exists():
                errors.append(f"{_name(sub)}'s own {assignment.course.code} TA assignment does not cover the whole "
                              "leave period, so they cannot act as your substitute for these dates.")
            elif overlapping_applications(sub, start, end).exists():
                errors.append(f"{_name(sub)} has leave booked during these dates and cannot act as your substitute.")
    elif data.substitute is not None or data.ta_assignment is not None:
        errors.append("A substitute TA can only be named on a TA Leave application.")
    ctx["ta_assignment"] = ta_assignment

    # --- Route: every stage must have an active approver configured right now.
    route = routing.route_for(scholar, category)
    ctx["route"] = route
    fic_assignment = ta_assignment  # only TA Leave pins an assignment; other leave resolves it per day
    for ws in route.stages.order_by("order"):
        if routing.resolve_stage_user(ws.stage, scholar, fic_assignment, on=as_of) is None:
            errors.append(f"Your application cannot be routed because the portal does not have "
                          f"{routing.STAGE_CONFIG_HINT[ws.stage]}. Please contact the administrator.")
    ctx["fic_assignment"] = fic_assignment

    # --- Balance
    portions, balance_errors = balance_svc.check_request(scholar, category, start, end)
    ctx["portions"] = portions
    if not errors:
        errors.extend(balance_errors)
    elif balance_errors:
        errors.extend(e for e in balance_errors if e not in errors)
    return errors, ctx


# ---------------------------------------------------------------------------
# Ledger helpers
# ---------------------------------------------------------------------------
def _reserve(app, portions, now, actor):
    for sem, days in portions:
        if days > 0:
            LedgerEntry.objects.create(scholar=app.scholar, category=app.category, semester=sem, application=app,
                                       entry_type=LedgerEntry.Type.RESERVE, days=days, created_by=actor,
                                       created_at=now, reason=f"Reserved for pending application {app.reference}")


def _net_reserved_by_semester(app):
    rows = (LedgerEntry.objects.filter(application=app, entry_type__in=[LedgerEntry.Type.RESERVE, LedgerEntry.Type.RELEASE])
            .values("semester_id").annotate(total=Sum("days")))
    return {r["semester_id"]: r["total"] for r in rows if r["total"]}


def _release(app, now, actor, why):
    for sem_id, net in _net_reserved_by_semester(app).items():
        LedgerEntry.objects.create(scholar=app.scholar, category=app.category, semester_id=sem_id, application=app,
                                   entry_type=LedgerEntry.Type.RELEASE, days=-net, created_by=actor, created_at=now,
                                   reason=f"Reservation released — application {app.reference} {why}")


def _deduct(app, now, actor):
    reserved = _net_reserved_by_semester(app)
    _release(app, now, actor, "approved")
    for sem_id, net in reserved.items():
        LedgerEntry.objects.create(scholar=app.scholar, category=app.category, semester_id=sem_id, application=app,
                                   entry_type=LedgerEntry.Type.DEDUCT, days=net, created_by=actor, created_at=now,
                                   reason=f"Deducted after final approval of {app.reference}")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
def _activate(step, now):
    app = step.application
    user = routing.resolve_stage_user(step.stage, app.scholar, app.ta_assignment if app.category.ta_only else None,
                                      on=timezone.localdate(now))
    step.status = ApprovalStep.Status.PENDING
    step.assigned_to = user
    step.activated_at = now
    step.save(update_fields=["status", "assigned_to", "activated_at"])
    if user:
        notify(user, f"Leave application {app.reference} needs your decision",
               f"{_name(app.scholar)} has requested {app.category.name} from {app.start_date:%d %b} to "
               f"{app.end_date:%d %b %Y} ({app.total_days} day(s)). It is now at the {step.stage_short} stage.",
               _link(app), Notification.Kind.ACTION)
    else:
        for admin in _admins():
            notify(admin, f"No approver available for {app.reference}",
                   f"The {step.stage_short} stage could not be assigned automatically. Open the application in the "
                   "admin portal and assign an approver.", reverse("adminpanel:application_detail", args=[app.pk]),
                   Notification.Kind.WARNING)
        audit(None, "workflow.unassigned", f"No active approver for {step.stage_short} stage of {app.reference}", app)


@transaction.atomic
def submit_application(scholar, data: LeaveRequestData, as_of=None, now=None, request=None):
    errors, ctx = validate_request(scholar, data, as_of=as_of)
    if errors:
        raise ApplicationInvalid(errors)
    now = now or timezone.now()
    route = ctx["route"]
    app = LeaveApplication.objects.create(
        reference=f"TMP-{uuid.uuid4().hex[:14]}", scholar=scholar, category=data.category,
        start_date=data.start_date, end_date=data.end_date,
        total_days=LeaveApplication.count_days(data.start_date, data.end_date),
        reason=data.reason.strip(), contact_phone=data.contact_phone.strip(),
        address_during_leave=data.address_during_leave.strip(),
        event_name=data.event_name.strip(), event_organizer=data.event_organizer.strip(),
        event_venue=data.event_venue.strip(), event_purpose=data.event_purpose.strip(),
        ta_assignment=ctx["ta_assignment"], substitute=data.substitute if data.category.ta_only else None,
        route=route, submitted_at=now)
    app.reference = f"LV-{now:%Y}-{app.pk:05d}"
    app.save(update_fields=["reference"])

    for f in data.files or []:
        if f:
            LeaveDocument.objects.create(application=app, file=f, original_name=f.name[:200],
                                         content_type=content_type_for(f.name), size=f.size,
                                         description=data.file_description[:200], uploaded_by=scholar)

    stages = list(route.stages.order_by("order"))
    steps = [ApprovalStep.objects.create(application=app, sequence=i + 1, stage=ws.stage,
                                         is_final=(i == len(stages) - 1)) for i, ws in enumerate(stages)]
    ApplicationEvent.objects.create(application=app, actor=scholar, actor_role="PhD Scholar",
                                    action=ApplicationEvent.Action.SUBMITTED, stage="SCHOLAR", timestamp=now)
    if data.category.tracks_balance:
        _reserve(app, ctx["portions"], now, scholar)
    _activate(steps[0], now)
    notify(scholar, f"Application {app.reference} submitted",
           f"Your {app.category.name} request has been sent to your {steps[0].stage_short} for review.",
           _link(app), Notification.Kind.INFO)
    if app.substitute:
        notify(app.substitute, f"You have been named as substitute TA ({app.reference})",
               f"{_name(scholar)} has named you to cover {app.ta_assignment.course.code} duties from "
               f"{app.start_date:%d %b} to {app.end_date:%d %b %Y}, subject to approval.", "", Notification.Kind.INFO)
    audit(scholar, "leave.submitted", f"Submitted {app.reference} ({app.category.name}, {app.total_days} days)",
          app, request=request)
    return app


def allowed_actions(step):
    return ["APPROVE", "REJECT"] if step.is_final else ["RECOMMEND", "REJECT"]


def can_act(user, step):
    return (user.is_authenticated and user.is_active and step.status == ApprovalStep.Status.PENDING
            and step.assigned_to_id == user.pk and step.application.status == LeaveApplication.Status.PENDING)


@transaction.atomic
def decide(step_id, user, action, comments="", now=None, request=None):
    now = now or timezone.now()
    step = ApprovalStep.objects.select_for_update().select_related("application").get(pk=step_id)
    app = LeaveApplication.objects.select_for_update().select_related("scholar", "category").get(pk=step.application_id)
    step.application = app
    comments = (comments or "").strip()

    if app.status != LeaveApplication.Status.PENDING:
        raise WorkflowError(f"Application {app.reference} is already {app.get_status_display().lower()}.")
    if step.status != ApprovalStep.Status.PENDING:
        raise WorkflowError("This stage has already been decided. No further action is needed.")
    if not user.is_active or step.assigned_to_id != user.pk:
        audit(user, "workflow.denied", f"Unauthorised decision attempt on {app.reference}", app, request=request)
        raise WorkflowError("You are not the approver for the current stage of this application.")
    if not routing.still_holds_stage(step.stage, user, app.scholar, on=timezone.localdate(now)):
        audit(user, "workflow.denied", f"Decision refused on {app.reference}: term as {step.stage_short} has ended",
              app, request=request)
        raise WorkflowError(f"Your term as {step.get_stage_display()} is not current, so you can no longer decide "
                            "this application. The administrator will reassign it.")
    if action not in allowed_actions(step):
        raise WorkflowError("That decision is not available at this stage.")
    if action == "REJECT" and len(comments) < 5:
        raise WorkflowError("Please give a reason for rejecting the application (at least 5 characters).")

    role_label = step.get_stage_display()
    step.acted_by = user
    step.acted_at = now
    step.comments = comments

    if action == "REJECT":
        step.status = ApprovalStep.Status.REJECTED
        step.save(update_fields=["status", "acted_by", "acted_at", "comments"])
        app.steps.filter(status=ApprovalStep.Status.WAITING).update(status=ApprovalStep.Status.NOT_REACHED)
        app.status = LeaveApplication.Status.REJECTED
        app.decided_at = now
        app.save(update_fields=["status", "decided_at", "updated_at"])
        ApplicationEvent.objects.create(application=app, actor=user, actor_role=role_label,
                                        action=ApplicationEvent.Action.REJECTED, stage=step.stage,
                                        comments=comments, timestamp=now)
        if app.category.tracks_balance:
            _release(app, now, user, "rejected")
        notify(app.scholar, f"Application {app.reference} was not approved",
               f"{_name(user)} ({role_label}) rejected your {app.category.name} request. Reason: {comments}",
               _link(app), Notification.Kind.WARNING)
        if app.substitute:
            notify(app.substitute, f"Substitute duty cancelled ({app.reference})",
                   f"The TA Leave of {_name(app.scholar)} was not approved, so no cover is needed.", "")
        audit(user, "leave.rejected", f"Rejected {app.reference} at {step.stage_short} stage", app,
              {"comments": comments}, request=request)
        return app

    if action == "APPROVE":
        step.status = ApprovalStep.Status.APPROVED
        step.save(update_fields=["status", "acted_by", "acted_at", "comments"])
        app.status = LeaveApplication.Status.APPROVED
        app.decided_at = now
        app.save(update_fields=["status", "decided_at", "updated_at"])
        ApplicationEvent.objects.create(application=app, actor=user, actor_role=role_label,
                                        action=ApplicationEvent.Action.APPROVED, stage=step.stage,
                                        comments=comments, timestamp=now)
        if app.category.tracks_balance:
            _deduct(app, now, user)
        notify(app.scholar, f"Application {app.reference} approved",
               f"Your {app.category.name} from {app.start_date:%d %b} to {app.end_date:%d %b %Y} received final "
               f"approval from the {role_label}.", _link(app), Notification.Kind.SUCCESS)
        earlier = {s.acted_by for s in app.steps.exclude(pk=step.pk).select_related("acted_by") if s.acted_by}
        for person in earlier:
            notify(person, f"Final decision: {app.reference} approved",
                   f"The {role_label} approved the application you recommended.", _link(app), Notification.Kind.INFO)
        if app.substitute:
            notify(app.substitute, f"Substitute duty confirmed ({app.reference})",
                   f"Please cover {app.ta_assignment.course.code} duties for {_name(app.scholar)} from "
                   f"{app.start_date:%d %b} to {app.end_date:%d %b %Y}.", "", Notification.Kind.ACTION)
        audit(user, "leave.approved", f"Final approval of {app.reference}", app, {"comments": comments}, request=request)
        return app

    # RECOMMEND -> move to the next stage
    step.status = ApprovalStep.Status.RECOMMENDED
    step.save(update_fields=["status", "acted_by", "acted_at", "comments"])
    ApplicationEvent.objects.create(application=app, actor=user, actor_role=role_label,
                                    action=ApplicationEvent.Action.RECOMMENDED, stage=step.stage,
                                    comments=comments, timestamp=now)
    next_step = app.steps.filter(status=ApprovalStep.Status.WAITING).order_by("sequence").first()
    if next_step is None:  # defensive: a route whose last step was not flagged final
        raise WorkflowError("The approval route is misconfigured: no further stage exists.")
    _activate(next_step, now)
    notify(app.scholar, f"Application {app.reference} moved to {next_step.stage_short}",
           f"{_name(user)} ({role_label}) recommended your request. It is now awaiting the {next_step.stage_short}.",
           _link(app), Notification.Kind.INFO)
    audit(user, "leave.recommended", f"Recommended {app.reference} at {step.stage_short} stage", app,
          {"comments": comments}, request=request)
    return app


@transaction.atomic
def withdraw(app_id, user, reason="", now=None, request=None):
    now = now or timezone.now()
    app = LeaveApplication.objects.select_for_update().get(pk=app_id)
    if app.scholar_id != user.pk:
        raise WorkflowError("Only the scholar who submitted the application can withdraw it.")
    if not PortalSettings.load().allow_withdrawal:
        raise WorkflowError("Withdrawal is currently disabled by the administrator.")
    if app.status != LeaveApplication.Status.PENDING:
        raise WorkflowError("Only applications that are still in review can be withdrawn.")
    current = app.steps.filter(status=ApprovalStep.Status.PENDING).select_related("assigned_to").first()
    app.steps.filter(status__in=[ApprovalStep.Status.PENDING, ApprovalStep.Status.WAITING]).update(
        status=ApprovalStep.Status.NOT_REACHED)
    app.status = LeaveApplication.Status.WITHDRAWN
    app.withdrawn_at = now
    app.save(update_fields=["status", "withdrawn_at", "updated_at"])
    ApplicationEvent.objects.create(application=app, actor=user, actor_role="PhD Scholar",
                                    action=ApplicationEvent.Action.WITHDRAWN, stage="SCHOLAR",
                                    comments=(reason or "").strip(), timestamp=now)
    if app.category.tracks_balance:
        _release(app, now, user, "withdrawn")
    if current and current.assigned_to:
        notify(current.assigned_to, f"{app.reference} withdrawn — no action needed",
               f"{_name(user)} withdrew this application before your decision.", _link(app))
    audit(user, "leave.withdrawn", f"Withdrew {app.reference}", app, request=request)
    return app


def reassignment_rule(stage, scholar):
    dept = scholar.profile.department
    return {
        Stage.SUPERVISOR: "The Thesis Supervisor stage can only be assigned to an active Thesis Supervisor.",
        Stage.FACULTY_INCHARGE: "The Faculty In-charge stage can only be assigned to an active Faculty In-charge.",
        Stage.HOD: f"The HOD stage can only be assigned to the current Head of {dept or 'the scholar’s department'}. "
                   "If the HOD has changed, update HOD assignments first.",
        Stage.DOAA: "The DOAA stage can only be assigned to the current DOAA office-holder.",
        Stage.DIRECTOR: "The Director stage can only be assigned to the current Director office-holder.",
    }[stage]


@transaction.atomic
def reassign_current_step(app_id, new_user, admin, reason, now=None, request=None):
    now = now or timezone.now()
    app = LeaveApplication.objects.select_for_update().get(pk=app_id)
    step = app.steps.filter(status=ApprovalStep.Status.PENDING).first()
    if app.status != LeaveApplication.Status.PENDING or step is None:
        raise WorkflowError("Only applications that are in review can be reassigned.")
    if not new_user.is_active or new_user.pk == app.scholar_id:
        raise WorkflowError("Choose an active approver other than the applicant.")
    if step.assigned_to_id == new_user.pk:
        raise WorkflowError(f"{_name(new_user)} is already the approver for this stage.")
    if not routing.eligible_stage_users(step.stage, app.scholar, on=timezone.localdate(now)).filter(pk=new_user.pk).exists():
        raise WorkflowError(reassignment_rule(step.stage, app.scholar))
    if not (reason or "").strip():
        raise WorkflowError("A reason is required when reassigning an approver.")
    old = step.assigned_to
    step.assigned_to = new_user
    step.save(update_fields=["assigned_to"])
    ApplicationEvent.objects.create(application=app, actor=admin, actor_role="Administrator",
                                    action=ApplicationEvent.Action.REASSIGNED, stage=step.stage,
                                    comments=f"{_name(old) if old else 'Unassigned'} → {_name(new_user)}. {reason.strip()}",
                                    timestamp=now)
    notify(new_user, f"Leave application {app.reference} needs your decision",
           f"The administrator assigned you the {step.stage_short} stage of this application.", _link(app),
           Notification.Kind.ACTION)
    audit(admin, "workflow.reassigned", f"Reassigned {step.stage_short} stage of {app.reference} to {_name(new_user)}",
          app, {"from": _name(old) if old else None, "reason": reason}, request=request)
    return step


@transaction.atomic
def adjust_balance(scholar, category, semester, days, reason, admin, now=None, request=None):
    if not category.tracks_balance:
        raise WorkflowError(f"{category.name} has no balance to adjust.")
    if days == 0:
        raise WorkflowError("The adjustment must be a non-zero number of days.")
    if not (reason or "").strip():
        raise WorkflowError("A reason is required for every manual adjustment.")
    now = now or timezone.now()
    if days < 0 and not category.allow_negative_balance:
        bal = balance_svc.semester_balance(scholar, category, semester)
        if bal.available + days < 0:
            raise WorkflowError(f"This would make the balance negative (available: {bal.available} days).")
    entry = LedgerEntry.objects.create(scholar=scholar, category=category, semester=semester,
                                       entry_type=LedgerEntry.Type.ADJUST, days=days, reason=reason.strip(),
                                       created_by=admin, created_at=now)
    audit(admin, "balance.adjusted", f"{days:+d} day(s) {category.name} for {_name(scholar)} in {semester}",
          scholar, {"reason": reason, "semester": str(semester)}, request=request)
    notify(scholar, f"Your {category.name} balance was adjusted",
           f"{days:+d} day(s) in {semester}. Reason: {reason}", reverse("leaves:balance"))
    return entry
