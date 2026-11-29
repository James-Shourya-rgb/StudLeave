from django import template
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()


@register.inclusion_tag("partials/field.html")
def field(bound_field, full=False, label=None):
    return {"f": bound_field, "full": full, "label": label or bound_field.label}


@register.filter
def initials(user):
    if not user:
        return "?"
    name = user.get_full_name() or user.username
    parts = [p for p in name.split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


@register.filter
def person(user):
    if not user:
        return "—"
    return user.get_full_name() or user.username


@register.simple_tag(takes_context=True)
def qs(context, **kwargs):
    """Rebuild the current query string with some values replaced (for pagination/tabs)."""
    params = context["request"].GET.copy()
    for k, v in kwargs.items():
        if v in (None, ""):
            params.pop(k, None)
        else:
            params[k] = v
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


@register.simple_tag(takes_context=True)
def active(context, *prefixes):
    path = context["request"].path
    return "active" if any(path.startswith(p) for p in prefixes) else ""


@register.filter
def step_state(step):
    return {"RECOMMENDED": "done", "APPROVED": "done", "PENDING": "current", "REJECTED": "rejected",
            "NOT_REACHED": "skipped", "WAITING": ""}.get(step.status, "")


@register.filter
def event_tone(action):
    return {"APPROVED": "approved", "RECOMMENDED": "approved", "REJECTED": "rejected", "WITHDRAWN": "muted",
            "SUBMITTED": "info", "REASSIGNED": "info"}.get(action, "muted")


@register.filter
def since(dt):
    if not dt:
        return ""
    days = (timezone.now() - dt).days
    if days <= 0:
        return "today"
    if days == 1:
        return "1 day"
    return f"{days} days"


@register.filter
def cell(value):
    """Render a CRUD table cell that may be plain text or a badge dict."""
    if isinstance(value, dict) and "badge" in value:
        return format_html('<span class="badge {}">{}</span>', value["tone"], value["badge"])
    return value if value not in (None, "") else mark_safe('<span class="muted">—</span>')


@register.filter
def get(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def signed(value):
    try:
        return f"{int(value):+d}"
    except (TypeError, ValueError):
        return value
