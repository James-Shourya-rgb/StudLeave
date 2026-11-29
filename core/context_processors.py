from accounts.models import Role

from .models import PortalSettings
from .permissions import is_admin, role_of

ROLE_HOME_LABEL = {
    Role.SCHOLAR: "PhD Scholar",
    Role.SUPERVISOR: "Thesis Supervisor",
    Role.FACULTY_INCHARGE: "Faculty In-charge",
    Role.HOD: "Head of Department",
    Role.DOAA: "DOAA",
    Role.DIRECTOR: "Director",
    Role.ADMIN: "Administrator",
}


def portal(request):
    user = request.user
    ctx = {"portal": PortalSettings.load()}
    if user.is_authenticated:
        from notifications.services import unread_count
        role = role_of(user)
        ctx.update({
            "user_role": role,
            "user_role_label": ROLE_HOME_LABEL.get(role, ""),
            "user_is_admin": is_admin(user),
            "user_is_scholar": role == Role.SCHOLAR,
            "user_is_approver": role in {Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR},
            "unread_notifications": unread_count(user),
        })
        if role in {Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR}:
            from leaves.models import ApprovalStep
            ctx["pending_review_count"] = ApprovalStep.objects.filter(
                assigned_to=user, status=ApprovalStep.Status.PENDING, application__status="PENDING").count()
    return ctx
