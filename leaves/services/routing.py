"""Who approves what.

Routes (sequence of stages) are stored in WorkflowRoute/WorkflowStage so the
administrator can change them without code changes. The person behind each
stage is resolved from configuration at the moment the stage becomes active:

    SUPERVISOR        -> scholar.profile.supervisor
    FACULTY_INCHARGE  -> Faculty In-charge of the application's TA assignment
                         (or of the scholar's primary TA assignment effective that day)
    HOD               -> HOD assignment of the scholar's department effective that day
    DOAA / DIRECTOR   -> office holder effective that day

"Effective" means is_active AND start_date <= day <= end_date (blank end =
open-ended), so expired or not-yet-started holders never receive applications.
"""
from django.contrib.auth import get_user_model
from django.utils import timezone

from accounts.models import FACULTY_ROLES, HODAssignment, OfficeHolder, Role
from ta.models import TAAssignment

from ..models import LeaveCategory, Stage, WorkflowRoute

User = get_user_model()

STAGE_CONFIG_HINT = {
    Stage.SUPERVISOR: "a thesis supervisor in your profile",
    Stage.FACULTY_INCHARGE: "a TA assignment (with a Faculty In-charge) that is valid on these dates",
    Stage.HOD: "a Head of Department for your department whose term is current",
    Stage.DOAA: "a DOAA whose term is current",
    Stage.DIRECTOR: "a Director whose term is current",
}

# Role a person must hold to be (re)assigned to each stage.
STAGE_ROLE = {
    Stage.SUPERVISOR: Role.SUPERVISOR,
    Stage.FACULTY_INCHARGE: Role.FACULTY_INCHARGE,
    Stage.HOD: Role.HOD,
    Stage.DOAA: Role.DOAA,
    Stage.DIRECTOR: Role.DIRECTOR,
}


def route_code_for(scholar, category):
    if category.route_override:
        return category.route_override
    if category.ta_only:
        return "TA"
    return "TA" if getattr(scholar.profile, "is_ta_scholar", False) else "REGULAR"


def route_for(scholar, category):
    return WorkflowRoute.objects.prefetch_related("stages").get(code=route_code_for(scholar, category))


def _ta_qs(scholar):
    return (TAAssignment.objects.filter(scholar=scholar)
            .select_related("course", "faculty_in_charge").prefetch_related("eligible_substitutes")
            .order_by("-is_primary", "course__code"))


def active_ta_assignments(scholar):
    """Assignments switched on by the administrator (regardless of dates)."""
    return _ta_qs(scholar).filter(is_active=True)


def ta_assignments_covering(scholar, start, end):
    """Assignments that are active and valid for the whole period start..end."""
    return _ta_qs(scholar).covering(start, end)


def primary_ta_assignment(scholar, on=None):
    """The scholar's TA assignment effective on the given day (primary first)."""
    return _ta_qs(scholar).effective(on).first()


def current_hod_assignment(department_id, on=None):
    if not department_id:
        return None
    return (HODAssignment.objects.effective(on).filter(department_id=department_id)
            .select_related("user").order_by("-start_date").first())


def current_office_holder(office, on=None):
    return (OfficeHolder.objects.effective(on).filter(office=office)
            .select_related("user").order_by("-start_date").first())


def _active(user, scholar):
    if user is None or not user.is_active or user.pk == scholar.pk:
        return None
    return user


def resolve_stage_user(stage, scholar, ta_assignment=None, on=None):
    on = on or timezone.localdate()
    profile = scholar.profile
    if stage == Stage.SUPERVISOR:
        return _active(profile.supervisor, scholar)
    if stage == Stage.FACULTY_INCHARGE:
        # TA Leave pins the assignment whose dates were checked against the leave period at
        # submission; other leave of a TA scholar uses the assignment effective on the day.
        assignment = ta_assignment if ta_assignment is not None and ta_assignment.is_active else None
        assignment = assignment or primary_ta_assignment(scholar, on)
        return _active(assignment.faculty_in_charge, scholar) if assignment else None
    if stage == Stage.HOD:
        hod = current_hod_assignment(profile.department_id, on)
        return _active(hod.user, scholar) if hod else None
    if stage in (Stage.DOAA, Stage.DIRECTOR):
        holder = current_office_holder(stage, on)
        return _active(holder.user, scholar) if holder else None
    return None


def eligible_stage_users(stage, scholar, on=None):
    """People who may be (re)assigned to a stage of this scholar's application today.

    SUPERVISOR        active users with the Thesis Supervisor role, plus the scholar's
                      configured supervisor (who may hold another faculty role)
    FACULTY_INCHARGE  active users with the Faculty In-charge role
    HOD               the HOD(s) of the scholar's department whose term is current
    DOAA / DIRECTOR   the current office holder
    """
    on = on or timezone.localdate()
    base = User.objects.filter(is_active=True).exclude(pk=scholar.pk)
    if stage == Stage.SUPERVISOR:
        qs = base.filter(profile__role=Role.SUPERVISOR)
        sup = scholar.profile.supervisor
        if sup is not None and getattr(sup.profile, "role", None) in FACULTY_ROLES:
            qs = qs | base.filter(pk=sup.pk)
        return qs.distinct()
    if stage == Stage.FACULTY_INCHARGE:
        return base.filter(profile__role=Role.FACULTY_INCHARGE)
    if stage == Stage.HOD:
        ids = HODAssignment.objects.effective(on).filter(
            department_id=scholar.profile.department_id).values_list("user_id", flat=True)
        return base.filter(pk__in=list(ids), profile__role__in=list(FACULTY_ROLES))
    if stage in (Stage.DOAA, Stage.DIRECTOR):
        ids = OfficeHolder.objects.effective(on).filter(office=stage).values_list("user_id", flat=True)
        return base.filter(pk__in=list(ids), profile__role=STAGE_ROLE[stage])
    return base.none()


def still_holds_stage(stage, user, scholar, on=None):
    """For institutional posts (HOD, DOAA, Director) the holder's term must still be current."""
    if stage in (Stage.HOD, Stage.DOAA, Stage.DIRECTOR):
        return eligible_stage_users(stage, scholar, on).filter(pk=user.pk).exists()
    return True


def preview_route(scholar, category: LeaveCategory, ta_assignment=None):
    """[(stage, user_or_None), ...] for showing the expected route before submitting."""
    route = route_for(scholar, category)
    return route, [(s.stage, resolve_stage_user(s.stage, scholar, ta_assignment)) for s in route.stages.order_by("order")]
