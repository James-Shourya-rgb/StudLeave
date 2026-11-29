"""Central place for role checks and data-scope rules.

Every view calls these helpers on the server; hiding links in templates is a
convenience only, never the access control.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from accounts.models import APPROVER_ROLES, HODAssignment, OfficeHolder, Role


def role_of(user):
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return Role.ADMIN
    profile = getattr(user, "profile", None)
    return profile.role if profile else None


def is_admin(user):
    return user.is_authenticated and user.is_active and (user.is_superuser or role_of(user) == Role.ADMIN)


def is_scholar(user):
    return user.is_authenticated and role_of(user) == Role.SCHOLAR


def is_approver(user):
    return user.is_authenticated and role_of(user) in APPROVER_ROLES


def role_required(*roles):
    """Allow only the given roles. Administrators are NOT implicitly allowed."""
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if role_of(request.user) not in roles:
                raise PermissionDenied("Your role does not have access to this page.")
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def admin_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_admin(request.user):
            raise PermissionDenied("Administrator access is required.")
        return view(request, *args, **kwargs)
    return wrapped


def hod_departments(user):
    """Departments this user heads TODAY (expired or future terms grant no access)."""
    return list(HODAssignment.objects.effective().filter(user=user).values_list("department_id", flat=True))


def holds_office(user):
    return OfficeHolder.objects.effective().filter(user=user).exists()


def scope_q(user):
    """Q filter on LeaveApplication for the applications an approver may see."""
    q = Q(steps__assigned_to=user) | Q(steps__acted_by=user) | Q(scholar__profile__supervisor=user)
    q |= Q(scholar__ta_assignments__faculty_in_charge=user, scholar__ta_assignments__is_active=True)
    depts = hod_departments(user)
    if depts:
        q |= Q(scholar__profile__department_id__in=depts)
    return q


def applications_visible_to(user):
    from leaves.models import LeaveApplication
    qs = LeaveApplication.objects.all()
    if is_admin(user):
        return qs
    if is_scholar(user):
        return qs.filter(scholar=user)
    if is_approver(user):
        if holds_office(user):
            return qs
        return qs.filter(scope_q(user)).distinct()
    return qs.none()


def can_view_application(user, app):
    if not user.is_authenticated or not user.is_active:
        return False
    if app.scholar_id == user.pk or is_admin(user):
        return True
    if not is_approver(user):
        return False
    return applications_visible_to(user).filter(pk=app.pk).exists()
