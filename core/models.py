from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class PortalSettings(models.Model):
    """Single-row table holding portal-wide configuration editable by the administrator."""

    institute_name = models.CharField(max_length=200, default="The LNM Institute of Information Technology, Jaipur")
    portal_name = models.CharField(max_length=100, default="PhD Scholar Leave Portal")
    max_upload_mb = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Largest supporting document a scholar may upload, in megabytes.")
    allowed_extensions = models.CharField(
        max_length=100, default="pdf,jpg,jpeg,png",
        help_text="Comma-separated list. Only PDF, JPG/JPEG and PNG are supported by the file checker.")
    max_documents_per_application = models.PositiveSmallIntegerField(default=3)
    allow_withdrawal = models.BooleanField(
        default=True, help_text="Scholars may withdraw an application while it is still awaiting a decision.")
    email_notifications = models.BooleanField(
        default=False, help_text="Also send notifications by email. The portal works fully without email.")
    support_contact = models.CharField(max_length=200, default="Academic Office (demo contact)")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "portal settings"
        verbose_name_plural = "portal settings"

    def __str__(self):
        return "Portal settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def extension_list(self):
        supported = {"pdf", "jpg", "jpeg", "png"}
        return [e.strip().lower().lstrip(".") for e in self.allowed_extensions.split(",")
                if e.strip().lower().lstrip(".") in supported]
