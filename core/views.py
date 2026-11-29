from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from accounts.models import Role

from .permissions import is_admin, role_of


def home(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    return redirect(dashboard_url_name(request.user))


def dashboard_url_name(user):
    if is_admin(user):
        return "adminpanel:overview"
    role = role_of(user)
    if role == Role.SCHOLAR:
        return "leaves:scholar_dashboard"
    if role in {Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR}:
        return "leaves:review"
    return "accounts:profile"


@login_required
def help_page(request):
    from leaves.models import LeaveCategory, WorkflowRoute
    return render(request, "core/help.html", {
        "categories": LeaveCategory.objects.filter(is_active=True),
        "routes": WorkflowRoute.objects.prefetch_related("stages"),
    })


def permission_denied(request, exception=None):
    return render(request, "core/error.html", {
        "code": 403, "title": "You don't have access to this page",
        "message": str(exception) if exception and str(exception) else
        "Your account's role does not allow this action. If you think this is a mistake, contact the administrator.",
    }, status=403)


def page_not_found(request, exception=None):
    return render(request, "core/error.html", {
        "code": 404, "title": "Page not found",
        "message": "The page or record you were looking for does not exist or has been removed.",
    }, status=404)
