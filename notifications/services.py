import logging

from django.conf import settings
from django.core.mail import send_mail

from .models import Notification

logger = logging.getLogger("studleave")


def notify(recipient, title, message="", link="", kind=Notification.Kind.INFO):
    """Create an in-app notification and, if enabled, send the same text by email.

    Email failures never break the workflow: the in-app notification is the
    source of truth.
    """
    if recipient is None or not recipient.is_active:
        return None
    note = Notification.objects.create(recipient=recipient, title=title[:200], message=message, link=link, kind=kind)
    from core.models import PortalSettings
    try:
        if PortalSettings.load().email_notifications and recipient.email:
            send_mail(subject=f"[StudLeave] {title}", message=f"{message}\n\n{link}".strip(),
                      from_email=settings.DEFAULT_FROM_EMAIL, recipient_list=[recipient.email], fail_silently=True)
    except Exception:  # pragma: no cover - defensive; email must never block approvals
        logger.exception("Email notification failed")
    return note


def unread_count(user):
    if not user.is_authenticated:
        return 0
    return Notification.objects.filter(recipient=user, is_read=False).count()
