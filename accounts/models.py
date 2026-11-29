from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from core.effective import EffectiveQuerySet


class Role(models.TextChoices):
    SCHOLAR = "SCHOLAR", "PhD Scholar"
    SUPERVISOR = "SUPERVISOR", "Thesis Supervisor"
    FACULTY_INCHARGE = "FACULTY_INCHARGE", "Faculty In-charge"
    HOD = "HOD", "Head of Department"
    DOAA = "DOAA", "DOAA"
    DIRECTOR = "DIRECTOR", "Director"
    ADMIN = "ADMIN", "Administrator"


APPROVER_ROLES = {Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD, Role.DOAA, Role.DIRECTOR}
# Faculty members who may supervise theses, act as Faculty In-charge or head a department.
FACULTY_ROLES = {Role.SUPERVISOR, Role.FACULTY_INCHARGE, Role.HOD}


class Department(models.Model):
    code = models.CharField(max_length=12, unique=True, help_text="Short code, e.g. CSE")
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def current_hod(self):
        assignment = self.hod_assignments.effective().select_related("user").order_by("-start_date").first()
        return assignment.user if assignment else None


class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.SCHOLAR)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT, related_name="members")
    designation = models.CharField(max_length=120, blank=True, help_text="Faculty/staff designation")
    phone = models.CharField(max_length=20, blank=True)
    # Scholar-specific fields
    roll_number = models.CharField(max_length=30, blank=True)
    programme = models.CharField(max_length=60, blank=True, default="Ph.D.")
    enrollment_date = models.DateField(null=True, blank=True)
    supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="supervised_scholars", help_text="Thesis supervisor (scholars only)")
    is_ta_scholar = models.BooleanField(
        default=False, help_text="Scholar holds a Teaching Assistantship. Enables the TA approval route and TA Leave.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["roll_number"], condition=~Q(roll_number=""), name="unique_roll_number"),
        ]

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.get_role_display()})"

    @property
    def is_scholar(self):
        return self.role == Role.SCHOLAR

    @property
    def is_approver(self):
        return self.role in APPROVER_ROLES

    def clean(self):
        if self.role == Role.SCHOLAR:
            if self.supervisor_id and self.supervisor_id == self.user_id:
                raise ValidationError({"supervisor": "A scholar cannot supervise themselves."})
            if self.supervisor_id:
                sup_role = getattr(getattr(self.supervisor, "profile", None), "role", None)
                if sup_role not in FACULTY_ROLES:
                    raise ValidationError({"supervisor": "The supervisor must be a faculty member."})
        else:
            if self.is_ta_scholar:
                raise ValidationError({"is_ta_scholar": "Only PhD scholars can be TA scholars."})


class HODAssignment(models.Model):
    """Department-wise Head of Department. Exactly one active assignment per department."""

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="hod_assignments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="hod_assignments")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = EffectiveQuerySet.as_manager()

    class Meta:
        ordering = ["department__name", "-start_date"]
        constraints = [
        ]  # overlapping active periods are prevented by HODAssignmentForm (date-aware)

    def __str__(self):
        return f"{self.user.get_full_name()} — HOD, {self.department}"

    def clean(self):
        role = getattr(getattr(self.user, "profile", None), "role", None) if self.user_id else None
        if self.user_id and role not in FACULTY_ROLES:
            raise ValidationError({"user": "The HOD must be a faculty member."})
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})


class OfficeHolder(models.Model):
    """Institute-level offices that sit in the approval chain (DOAA and Director)."""

    class Office(models.TextChoices):
        DOAA = "DOAA", "Dean of Academic Affairs (DOAA)"
        DIRECTOR = "DIRECTOR", "Director"

    office = models.CharField(max_length=10, choices=Office.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="offices")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = EffectiveQuerySet.as_manager()

    class Meta:
        ordering = ["office", "-start_date"]
        constraints = [
        ]  # overlapping active periods are prevented by OfficeHolderForm (date-aware)

    def __str__(self):
        return f"{self.get_office_display()}: {self.user.get_full_name()}"

    def clean(self):
        role = getattr(getattr(self.user, "profile", None), "role", None) if self.user_id else None
        if self.user_id and role != self.office:
            raise ValidationError({"user": f"Choose a user whose role is {self.get_office_display()}."})
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})
