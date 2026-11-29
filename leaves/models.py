from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .storage import private_storage


# ---------------------------------------------------------------------------
# Academic calendar
# ---------------------------------------------------------------------------
class AcademicYear(models.Model):
    name = models.CharField(max_length=20, unique=True, help_text="e.g. 2026-27")
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        ordering = ["-start_date"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": "The academic year must end after it starts."})


class Semester(models.Model):
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT, related_name="semesters")
    term_number = models.PositiveSmallIntegerField(
        help_text="Order of the semester inside its academic year (1 = first semester, 2 = second).")
    name = models.CharField(max_length=60, help_text="e.g. Semester 1 (Odd)")
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=False, help_text="The semester shown by default on dashboards.")

    class Meta:
        ordering = ["start_date"]
        constraints = [
            models.UniqueConstraint(fields=["academic_year", "term_number"], name="unique_term_per_year"),
            models.UniqueConstraint(fields=["is_active"], condition=Q(is_active=True), name="single_active_semester"),
        ]

    def __str__(self):
        return f"{self.academic_year.name} {self.name}"

    @property
    def label(self):
        return str(self)

    def clean(self):
        errors = {}
        if self.start_date and self.end_date:
            if self.end_date < self.start_date:
                errors["end_date"] = "Semester end date must be on or after its start date."
            if self.academic_year_id:
                ay = self.academic_year
                if self.start_date < ay.start_date or self.end_date > ay.end_date:
                    errors["start_date"] = (f"Semester dates must lie inside academic year {ay.name} "
                                            f"({ay.start_date:%d %b %Y} – {ay.end_date:%d %b %Y}).")
            overlapping = Semester.objects.filter(start_date__lte=self.end_date, end_date__gte=self.start_date)
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                errors["start_date"] = f"These dates overlap with {overlapping.first()}."
        if errors:
            raise ValidationError(errors)


# ---------------------------------------------------------------------------
# Leave policy configuration
# ---------------------------------------------------------------------------
class LeaveCategory(models.Model):
    class RouteOverride(models.TextChoices):
        AUTO = "", "Automatic (TA route for TA scholars, regular route otherwise)"
        REGULAR = "REGULAR", "Always use the regular route"
        TA = "TA", "Always use the TA route"

    code = models.SlugField(max_length=30, unique=True, help_text="Internal identifier, e.g. CASUAL")
    name = models.CharField(max_length=80)
    short_name = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True, help_text="Shown to scholars when they choose this category.")
    policy_note = models.TextField(blank=True, help_text="Policy status / assumptions shown to users.")
    is_active = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False, editable=False,
                                    help_text="Built-in categories cannot be deleted; their code is fixed.")
    sort_order = models.PositiveSmallIntegerField(default=50)
    color = models.CharField(max_length=7, default="#3b5bdb")

    # Balance accounting
    quota_per_semester = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Calendar days granted each semester. Leave blank if this category has no quota.")
    carry_forward_within_year = models.BooleanField(
        default=False, help_text="Unused balance moves to the next semester of the same academic year.")
    carry_forward_cap = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Maximum days carried forward (blank = no cap).")
    allow_negative_balance = models.BooleanField(default=False)

    # Application rules
    requires_document = models.BooleanField(default=False)
    document_label = models.CharField(max_length=120, blank=True, default="Supporting document")
    requires_event_details = models.BooleanField(default=False, help_text="Ask for event, organiser, venue and purpose.")
    ta_only = models.BooleanField(default=False, help_text="Only TA scholars may apply (enforced on the server).")
    allow_backdated = models.BooleanField(default=False, help_text="Allow a start date in the past.")
    max_days_per_application = models.PositiveSmallIntegerField(null=True, blank=True)
    route_override = models.CharField(max_length=10, choices=RouteOverride.choices, blank=True, default="")

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "leave categories"

    def __str__(self):
        return self.name

    @property
    def tracks_balance(self):
        return self.quota_per_semester is not None


class WorkflowRoute(models.Model):
    code = models.SlugField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=250, blank=True)

    def __str__(self):
        return self.name

    @property
    def stage_list(self):
        return list(self.stages.order_by("order").values_list("stage", flat=True))


class Stage(models.TextChoices):
    SUPERVISOR = "SUPERVISOR", "Thesis Supervisor"
    FACULTY_INCHARGE = "FACULTY_INCHARGE", "Faculty In-charge"
    HOD = "HOD", "Head of Department"
    DOAA = "DOAA", "DOAA"
    DIRECTOR = "DIRECTOR", "Director"


STAGE_SHORT = {
    Stage.SUPERVISOR: "Supervisor",
    Stage.FACULTY_INCHARGE: "Faculty In-charge",
    Stage.HOD: "HOD",
    Stage.DOAA: "DOAA",
    Stage.DIRECTOR: "Director",
}


class WorkflowStage(models.Model):
    route = models.ForeignKey(WorkflowRoute, on_delete=models.CASCADE, related_name="stages")
    order = models.PositiveSmallIntegerField()
    stage = models.CharField(max_length=20, choices=Stage.choices)

    class Meta:
        ordering = ["route", "order"]
        constraints = [
            models.UniqueConstraint(fields=["route", "order"], name="unique_stage_order"),
            models.UniqueConstraint(fields=["route", "stage"], name="unique_stage_in_route"),
        ]

    def __str__(self):
        return f"{self.route.code} #{self.order}: {self.get_stage_display()}"


# ---------------------------------------------------------------------------
# Applications and approvals
# ---------------------------------------------------------------------------
class LeaveApplication(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "In review"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    reference = models.CharField(max_length=20, unique=True, editable=False)
    scholar = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_applications")
    category = models.ForeignKey(LeaveCategory, on_delete=models.PROTECT, related_name="applications")
    start_date = models.DateField()
    end_date = models.DateField()
    total_days = models.PositiveSmallIntegerField()
    reason = models.TextField()
    contact_phone = models.CharField(max_length=20, blank=True)
    address_during_leave = models.CharField(max_length=250, blank=True)

    # On-duty / event details
    event_name = models.CharField(max_length=200, blank=True)
    event_organizer = models.CharField(max_length=200, blank=True)
    event_venue = models.CharField(max_length=200, blank=True)
    event_purpose = models.CharField(max_length=300, blank=True)

    # TA arrangement (filled automatically from the TA module)
    ta_assignment = models.ForeignKey("ta.TAAssignment", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="leave_applications")
    substitute = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="substitute_duties")

    route = models.ForeignKey(WorkflowRoute, on_delete=models.PROTECT, related_name="applications")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    submitted_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(end_date__gte=models.F("start_date")), name="leave_end_after_start"),
        ]

    def __str__(self):
        return f"{self.reference} — {self.scholar.get_full_name()} ({self.category.name})"

    @staticmethod
    def count_days(start, end):
        """Calendar days, inclusive of both ends. Weekends and holidays count."""
        return (end - start).days + 1

    @property
    def current_step(self):
        cache = getattr(self, "_prefetched_objects_cache", {})
        if "steps" in cache:
            return next((s for s in self.steps.all() if s.status == ApprovalStep.Status.PENDING), None)
        return self.steps.filter(status=ApprovalStep.Status.PENDING).first()

    @property
    def status_label(self):
        if self.status == self.Status.PENDING:
            step = self.current_step
            return f"Awaiting {STAGE_SHORT.get(step.stage, step.get_stage_display())}" if step else "Submitted"
        return self.get_status_display()

    @property
    def status_tone(self):
        return {"PENDING": "pending", "APPROVED": "approved", "REJECTED": "rejected",
                "WITHDRAWN": "muted"}[self.status]

    @property
    def is_open(self):
        return self.status == self.Status.PENDING

    def date_range(self):
        day = self.start_date
        while day <= self.end_date:
            yield day
            day += timedelta(days=1)


class ApprovalStep(models.Model):
    class Status(models.TextChoices):
        WAITING = "WAITING", "Not yet reached"
        PENDING = "PENDING", "Awaiting decision"
        RECOMMENDED = "RECOMMENDED", "Recommended"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        NOT_REACHED = "NOT_REACHED", "Not required"

    application = models.ForeignKey(LeaveApplication, on_delete=models.CASCADE, related_name="steps")
    sequence = models.PositiveSmallIntegerField()
    stage = models.CharField(max_length=20, choices=Stage.choices)
    is_final = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="assigned_steps")
    activated_at = models.DateTimeField(null=True, blank=True)
    acted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="acted_steps")
    acted_at = models.DateTimeField(null=True, blank=True)
    comments = models.TextField(blank=True)

    class Meta:
        ordering = ["application", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["application", "sequence"], name="unique_step_sequence"),
            models.UniqueConstraint(fields=["application"], condition=Q(status="PENDING"),
                                    name="one_pending_step_per_application"),
        ]

    def __str__(self):
        return f"{self.application.reference} step {self.sequence} ({self.stage}) — {self.status}"

    @property
    def stage_short(self):
        return STAGE_SHORT.get(self.stage, self.get_stage_display())

    @property
    def is_decided(self):
        return self.status in {self.Status.RECOMMENDED, self.Status.APPROVED, self.Status.REJECTED}


class ApplicationEvent(models.Model):
    """Human-readable timeline of everything that happened to an application."""

    class Action(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        RECOMMENDED = "RECOMMENDED", "Recommended"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"
        REASSIGNED = "REASSIGNED", "Approver reassigned"
        FORWARDED = "FORWARDED", "Forwarded"
        NOTE = "NOTE", "Note"

    application = models.ForeignKey(LeaveApplication, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    actor_role = models.CharField(max_length=40, blank=True)
    action = models.CharField(max_length=12, choices=Action.choices)
    stage = models.CharField(max_length=20, blank=True)
    comments = models.TextField(blank=True)
    timestamp = models.DateTimeField()

    class Meta:
        ordering = ["timestamp", "id"]


def _document_path(instance, filename):
    import uuid
    from pathlib import Path
    ext = Path(filename).suffix.lower()
    return f"leave_documents/{instance.application.submitted_at:%Y/%m}/{uuid.uuid4().hex}{ext}"


class LeaveDocument(models.Model):
    application = models.ForeignKey(LeaveApplication, on_delete=models.CASCADE, related_name="documents")
    file = models.FileField(upload_to=_document_path, max_length=255, storage=private_storage)
    original_name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=60)
    size = models.PositiveIntegerField()
    description = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at"]

    def __str__(self):
        return self.original_name


# ---------------------------------------------------------------------------
# Leave ledger — every balance figure is derived from these rows
# ---------------------------------------------------------------------------
class LedgerEntry(models.Model):
    class Type(models.TextChoices):
        RESERVE = "RESERVE", "Reserved for pending application"
        RELEASE = "RELEASE", "Reservation released"
        DEDUCT = "DEDUCT", "Deducted after final approval"
        ADJUST = "ADJUST", "Manual adjustment"

    scholar = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ledger_entries")
    category = models.ForeignKey(LeaveCategory, on_delete=models.PROTECT, related_name="ledger_entries")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="ledger_entries")
    application = models.ForeignKey(LeaveApplication, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="ledger_entries")
    entry_type = models.CharField(max_length=8, choices=Type.choices)
    days = models.IntegerField(help_text="RESERVE/DEDUCT positive, RELEASE negative, ADJUST signed")
    reason = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="ledger_entries_created")
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["scholar", "category", "semester"])]

    def __str__(self):
        return f"{self.scholar} {self.entry_type} {self.days} ({self.semester})"

    def clean(self):
        if self.entry_type == self.Type.ADJUST and not self.reason.strip():
            raise ValidationError({"reason": "A reason is required for manual adjustments."})
