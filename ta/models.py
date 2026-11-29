from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from core.effective import EffectiveQuerySet, covers


class Course(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    department = models.ForeignKey("accounts.Department", on_delete=models.PROTECT, related_name="courses")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class TAAssignment(models.Model):
    """A scholar's teaching assistantship for one course, supervised by a Faculty In-charge."""

    scholar = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ta_assignments")
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="ta_assignments")
    faculty_in_charge = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="managed_ta_assignments")
    eligible_substitutes = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="substitute_for_assignments",
        help_text="TA scholars of the same course who may cover this scholar's duties.")
    is_primary = models.BooleanField(
        default=True, help_text="The Faculty In-charge of the primary assignment reviews this scholar's general leave.")
    is_active = models.BooleanField(default=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EffectiveQuerySet.as_manager()

    class Meta:
        ordering = ["course__code", "scholar__first_name"]
        # Overlapping active periods for the same scholar and course are prevented by TAAssignmentForm.

    def covers(self, start, end):
        """True if this assignment is active and valid on every day from start to end."""
        return covers(self, start, end)

    def __str__(self):
        return f"{self.scholar.get_full_name()} — TA, {self.course.code}"

    def clean(self):
        from accounts.models import Role
        if self.scholar_id:
            profile = getattr(self.scholar, "profile", None)
            if not profile or profile.role != Role.SCHOLAR:
                raise ValidationError({"scholar": "Only PhD scholars can hold TA assignments."})
            if not profile.is_ta_scholar:
                raise ValidationError({"scholar": "Mark this scholar as a TA scholar in their profile first."})
        if self.faculty_in_charge_id:
            role = getattr(getattr(self.faculty_in_charge, "profile", None), "role", None)
            if role not in {Role.FACULTY_INCHARGE, Role.SUPERVISOR, Role.HOD}:
                raise ValidationError({"faculty_in_charge": "The Faculty In-charge must be a faculty member."})
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})
