from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from audit.services import client_ip
from audit.services import record as audit
from core.views import dashboard_url_name


class LoginForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "The username or password is incorrect. Please try again.",
        "inactive": "This account has been deactivated. Please contact the administrator.",
    }


def _throttle_key(request, username):
    return f"login-fail:{(username or '').lower()}:{client_ip(request)}"


def login_view(request):
    if request.user.is_authenticated:
        return redirect(dashboard_url_name(request.user))
    form = LoginForm(request, data=request.POST or None)
    locked = False
    if request.method == "POST":
        username = request.POST.get("username", "")
        key = _throttle_key(request, username)
        failures = cache.get(key, 0)
        if failures >= settings.LOGIN_MAX_FAILURES:
            locked = True
            messages.error(request, "Too many failed attempts. Please wait a few minutes before trying again.")
        elif form.is_valid():
            user = form.get_user()
            cache.delete(key)
            login(request, user)
            audit(user, "auth.login", "Signed in", user, request=request)
            nxt = request.POST.get("next") or request.GET.get("next")
            if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                                       require_https=request.is_secure()):
                return redirect(nxt)
            return redirect(dashboard_url_name(user))
        else:
            cache.set(key, failures + 1, settings.LOGIN_LOCKOUT_SECONDS)
            audit(None, "auth.failed", f"Failed sign-in for '{username[:60]}'", request=request)
    return render(request, "accounts/login.html", {"form": form, "locked": locked,
                                                   "next": request.GET.get("next", ""),
                                                   "demo": _demo_accounts() if settings.SHOW_DEMO_LOGINS else None})


def _demo_accounts():
    """Sign-in helper for demonstrations: one row per active account, read from the database."""
    from django.contrib.auth import get_user_model
    from accounts.models import Role
    from leaves.management.commands.seed_demo import ADMIN_PASSWORD, DEMO_PASSWORD
    order = [Role.SCHOLAR, Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR, Role.ADMIN]
    users = (get_user_model().objects.filter(is_active=True, profile__isnull=False)
             .select_related("profile__department").order_by("first_name"))
    rows = sorted(users, key=lambda u: (order.index(u.profile.role) if u.profile.role in order else 99, u.first_name))
    out = []
    for u in rows:
        detail = u.profile.get_role_display()
        if u.profile.department and u.profile.role != Role.ADMIN:
            detail += f" · {u.profile.department.code}"
        if u.profile.is_ta_scholar:
            detail += " · TA"
        out.append({"username": u.username, "name": u.get_full_name(), "detail": detail,
                    "password": ADMIN_PASSWORD if u.profile.role == Role.ADMIN else DEMO_PASSWORD})
    return out


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        audit(request.user, "auth.logout", "Signed out", request.user, request=request)
    logout(request)
    messages.success(request, "You have been signed out.")
    return redirect("accounts:login")


@login_required
def profile_view(request):
    user = request.user
    profile = getattr(user, "profile", None)
    from accounts.models import HODAssignment, OfficeHolder
    from ta.models import TAAssignment
    context = {
        "profile": profile,
        "hod_of": HODAssignment.objects.effective().filter(user=user).select_related("department"),
        "offices": OfficeHolder.objects.effective().filter(user=user),
        "scholars": user.supervised_scholars.select_related("user", "department") if profile else [],
        "ta_assignments": TAAssignment.objects.filter(scholar=user, is_active=True).select_related("course", "faculty_in_charge"),
        "fic_assignments": TAAssignment.objects.filter(faculty_in_charge=user, is_active=True).select_related("course", "scholar"),
    }
    return render(request, "accounts/profile.html", context)


@login_required
def password_change(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        audit(user, "auth.password_changed", "Changed own password", user, request=request)
        messages.success(request, "Your password has been changed.")
        return redirect("accounts:profile")
    return render(request, "accounts/password_change.html", {"form": form})
