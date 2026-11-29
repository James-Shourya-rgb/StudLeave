from .models import AuditLog


def client_ip(request):
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")
    return ip or None


def record(actor, action, summary, obj=None, details=None, request=None):
    """Append an entry to the audit log. Never raises for logging problems of the caller's data."""
    name = ""
    if actor is not None and getattr(actor, "pk", None):
        name = actor.get_full_name() or actor.username
    elif actor is None:
        name = "System"
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        actor_name=name[:150],
        action=action[:60],
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(getattr(obj, "pk", "") or "") if obj is not None else "",
        summary=str(summary)[:300],
        details=details or {},
        ip_address=client_ip(request),
    )
