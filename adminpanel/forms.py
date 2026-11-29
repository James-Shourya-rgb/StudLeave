from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils import timezone

from accounts.models import FACULTY_ROLES, Department, HODAssignment, OfficeHolder, Profile, Role
from core.models import PortalSettings
from leaves.models import AcademicYear, LeaveCategory, Semester, Stage
from ta.models import Course, TAAssignment

User = get_user_model()


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None, format="%Y-%m-%d"):
        super().__init__(attrs=attrs, format=format)


def person_label(u):
    role = getattr(getattr(u, "profile", None), "get_role_display", lambda: "")()
    return f"{u.get_full_name() or u.username} — {role}" if role else (u.get_full_name() or u.username)


def faculty_users():
    return User.objects.filter(is_active=True, profile__role__in=list(FACULTY_ROLES)).order_by("first_name", "last_name")


class PersonChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return person_label(obj)


class PeopleMultipleField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.username


# ---------------------------------------------------------------------------
# Users and profiles
# ---------------------------------------------------------------------------
class UserAccountForm(forms.Form):
    username = forms.CharField(max_length=150, help_text="Used to sign in. Letters, digits and . _ - only.")
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(required=False)
    role = forms.ChoiceField(choices=Role.choices)
    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_active=True), required=False)
    designation = forms.CharField(max_length=120, required=False)
    phone = forms.CharField(max_length=20, required=False)
    is_active = forms.BooleanField(required=False, initial=True, label="Account is active")
    roll_number = forms.CharField(max_length=30, required=False, help_text="Scholars only")
    programme = forms.CharField(max_length=60, required=False, initial="Ph.D.")
    enrollment_date = forms.DateField(required=False, widget=DateInput())
    supervisor = PersonChoiceField(queryset=User.objects.none(), required=False, help_text="Scholars only")
    is_ta_scholar = forms.BooleanField(required=False, label="Scholar is a Teaching Assistant (TA scholar)")
    password = forms.CharField(widget=forms.PasswordInput(render_value=False), required=False,
                               help_text="Required for new accounts. Leave blank to keep the current password.")

    def __init__(self, *args, instance=None, **kwargs):
        self.instance = instance
        if instance is not None and "initial" not in kwargs:
            p = getattr(instance, "profile", None)
            kwargs["initial"] = {
                "username": instance.username, "first_name": instance.first_name, "last_name": instance.last_name,
                "email": instance.email, "is_active": instance.is_active,
                "role": p.role if p else Role.SCHOLAR, "department": p.department_id if p else None,
                "designation": p.designation if p else "", "phone": p.phone if p else "",
                "roll_number": p.roll_number if p else "", "programme": p.programme if p else "",
                "enrollment_date": p.enrollment_date if p else None,
                "supervisor": p.supervisor_id if p else None, "is_ta_scholar": p.is_ta_scholar if p else False,
            }
        super().__init__(*args, **kwargs)
        qs = faculty_users()
        if instance is not None:
            qs = qs.exclude(pk=instance.pk)
        self.fields["supervisor"].queryset = qs

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        import re
        if not re.fullmatch(r"[A-Za-z0-9._-]+", username):
            raise forms.ValidationError("Use only letters, digits, dots, underscores and hyphens.")
        qs = User.objects.filter(username__iexact=username)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("This username is already taken.")
        return username

    def clean_roll_number(self):
        roll = self.cleaned_data.get("roll_number", "").strip()
        if roll:
            qs = Profile.objects.filter(roll_number__iexact=roll)
            if self.instance is not None:
                qs = qs.exclude(user=self.instance)
            if qs.exists():
                raise forms.ValidationError("Another scholar already has this roll number.")
        return roll

    def clean(self):
        cd = super().clean()
        role = cd.get("role")
        if role == Role.SCHOLAR:
            if not cd.get("department"):
                self.add_error("department", "Scholars must belong to a department (used for HOD routing).")
            if not cd.get("roll_number"):
                self.add_error("roll_number", "Enter the scholar's roll number.")
        else:
            if cd.get("is_ta_scholar"):
                self.add_error("is_ta_scholar", "Only PhD scholars can be TA scholars.")
            cd["supervisor"] = None
            cd["is_ta_scholar"] = False
        if role in FACULTY_ROLES and not cd.get("department"):
            self.add_error("department", "Faculty members must belong to a department.")
        pw = cd.get("password")
        if self.instance is None and not pw:
            self.add_error("password", "Set an initial password for the new account.")
        if pw:
            probe = self.instance or User(username=cd.get("username", ""), first_name=cd.get("first_name", ""),
                                          email=cd.get("email", ""))
            try:
                validate_password(pw, probe)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        if self.instance is not None:
            old_role = getattr(getattr(self.instance, "profile", None), "role", None)
            if old_role == Role.SCHOLAR and role != Role.SCHOLAR and self.instance.leave_applications.exists():
                self.add_error("role", "This scholar has leave applications; their role cannot be changed.")
            if old_role == Role.SCHOLAR and role == Role.SCHOLAR and not cd.get("is_ta_scholar") \
                    and TAAssignment.objects.filter(scholar=self.instance, is_active=True).exists():
                self.add_error("is_ta_scholar", "Deactivate this scholar's TA assignments before removing TA status.")
        return cd

    @transaction.atomic
    def save(self):
        cd = self.cleaned_data
        user = self.instance or User()
        user.username = cd["username"]
        user.first_name = cd["first_name"]
        user.last_name = cd.get("last_name", "")
        user.email = cd.get("email", "")
        user.is_active = cd.get("is_active", False)
        user.is_staff = False
        if cd.get("password"):
            user.set_password(cd["password"])
        user.save()
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.role = cd["role"]
        profile.department = cd.get("department")
        profile.designation = cd.get("designation", "")
        profile.phone = cd.get("phone", "")
        profile.roll_number = cd.get("roll_number", "") if cd["role"] == Role.SCHOLAR else ""
        profile.programme = cd.get("programme", "") if cd["role"] == Role.SCHOLAR else ""
        profile.enrollment_date = cd.get("enrollment_date") if cd["role"] == Role.SCHOLAR else None
        profile.supervisor = cd.get("supervisor") if cd["role"] == Role.SCHOLAR else None
        profile.is_ta_scholar = bool(cd.get("is_ta_scholar")) if cd["role"] == Role.SCHOLAR else False
        profile.full_clean()
        profile.save()
        return user


class PasswordResetForm(forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput)

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_password(self):
        pw = self.cleaned_data["new_password"]
        validate_password(pw, self.user)
        return pw


class SupervisorAssignForm(forms.Form):
    scholar = forms.ModelChoiceField(queryset=User.objects.filter(profile__role=Role.SCHOLAR))
    supervisor = PersonChoiceField(queryset=User.objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supervisor"].queryset = faculty_users()


# ---------------------------------------------------------------------------
# Generic model forms for the admin sections
# ---------------------------------------------------------------------------
class StyledModelForm(forms.ModelForm):
    pass


def _fmt(d):
    return d.strftime("%d %b %Y") if d else "open-ended"


class HandoverMixin:
    """Effective-dated posts (HOD per department, DOAA, Director).

    Saving an active assignment that starts after an existing open-ended (or later-ending)
    holder's start automatically ends the previous holder's term the day before, so a
    future handover can be scheduled without cutting the current holder off today. Any
    other overlap is reported as a validation error.
    """
    scope_field = None  # "department" or "office"

    def _overlap_errors(self, cd):
        from datetime import timedelta
        self._to_close = []
        start, end = cd.get("start_date"), cd.get("end_date")
        scope = cd.get(self.scope_field)
        if not (cd.get("is_active") and start and scope):
            return
        others = self._meta.model.objects.filter(**{self.scope_field: scope}).overlapping(start, end)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        for other in others:
            if other.start_date < start:
                self._to_close.append((other, start - timedelta(days=1)))
            else:
                self.add_error("start_date", f"Overlaps {other.user.get_full_name()}'s term "
                                             f"({_fmt(other.start_date)} – {_fmt(other.end_date)}). "
                                             "Adjust the dates or deactivate that record first.")

    def clean(self):
        cd = super().clean()
        if cd.get("end_date") and cd.get("start_date") and cd["end_date"] < cd["start_date"]:
            self.add_error("end_date", "End date cannot be before start date.")
        else:
            self._overlap_errors(cd)
        return cd

    @transaction.atomic
    def save(self, commit=True):
        obj = super().save(commit=False)
        for other, new_end in getattr(self, "_to_close", []):
            other.end_date = new_end
            other.save(update_fields=["end_date"])
        obj.save()
        return obj


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["code", "name", "is_active"]

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()


class HODAssignmentForm(HandoverMixin, StyledModelForm):
    scope_field = "department"
    user = PersonChoiceField(queryset=User.objects.none(), label="Head of Department")

    class Meta:
        model = HODAssignment
        fields = ["department", "user", "start_date", "end_date", "is_active"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}
        help_texts = {"is_active": "An active assignment starting later than the current HOD's start ends the "
                                   "current HOD's term the day before. Leave the end date blank for an open term."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = faculty_users()
        self.fields["department"].queryset = Department.objects.filter(is_active=True)
        if not self.instance.pk:
            self.initial.setdefault("start_date", timezone.localdate())



class OfficeHolderForm(HandoverMixin, StyledModelForm):
    scope_field = "office"
    user = PersonChoiceField(queryset=User.objects.filter(is_active=True, profile__role__in=[Role.DOAA, Role.DIRECTOR]))

    class Meta:
        model = OfficeHolder
        fields = ["office", "user", "start_date", "end_date", "is_active"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}
        help_texts = {"is_active": "An active holder starting later than the current holder's start ends the "
                                   "current holder's term the day before."}


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ["code", "name", "department", "is_active"]

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()


class TAAssignmentForm(StyledModelForm):
    scholar = PersonChoiceField(queryset=User.objects.none(), help_text="Only scholars marked as TA scholars are listed.")
    faculty_in_charge = PersonChoiceField(queryset=User.objects.none())
    eligible_substitutes = PeopleMultipleField(queryset=User.objects.none(), required=False,
                                               widget=forms.CheckboxSelectMultiple,
                                               help_text="Must be active TAs of the same course.")

    class Meta:
        model = TAAssignment
        fields = ["scholar", "course", "faculty_in_charge", "eligible_substitutes", "is_primary", "is_active",
                  "start_date", "end_date", "notes"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tas = User.objects.filter(is_active=True, profile__role=Role.SCHOLAR, profile__is_ta_scholar=True)
        if self.instance.pk:
            tas = tas | User.objects.filter(pk=self.instance.scholar_id)
        self.fields["scholar"].queryset = tas.distinct().order_by("first_name")
        self.fields["faculty_in_charge"].queryset = faculty_users()
        self.fields["course"].queryset = Course.objects.filter(is_active=True)
        self.fields["eligible_substitutes"].queryset = User.objects.filter(
            is_active=True, profile__role=Role.SCHOLAR, profile__is_ta_scholar=True).order_by("first_name")
        if not self.instance.pk:
            self.initial.setdefault("start_date", timezone.localdate())

    def clean(self):
        cd = super().clean()
        scholar, course = cd.get("scholar"), cd.get("course")
        subs = cd.get("eligible_substitutes") or []
        start, end = cd.get("start_date"), cd.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date cannot be before start date.")
            return cd
        if scholar and course and cd.get("is_active") and start:
            clash = TAAssignment.objects.filter(scholar=scholar, course=course).overlapping(start, end)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error("course", "This scholar already has an active assignment for this course in an "
                                         "overlapping period.")
        bad = []
        for sub in subs:
            if scholar and sub.pk == scholar.pk:
                self.add_error("eligible_substitutes", "A scholar cannot be their own substitute.")
                continue
            # The substitute must teach the same course at some point during this assignment.
            if course and not (start and TAAssignment.objects.filter(scholar=sub, course=course)
                               .overlapping(start, end).exists()):
                bad.append(sub.get_full_name())
        if bad:
            self.add_error("eligible_substitutes",
                           f"Not active TAs of {course.code if course else 'this course'} during this period: "
                           f"{', '.join(bad)}. A substitute must be assigned to the same course.")
        return cd

    @transaction.atomic
    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.is_primary and obj.is_active:
            TAAssignment.objects.filter(scholar=obj.scholar, is_primary=True).exclude(pk=obj.pk).update(is_primary=False)
        obj.save()
        self.save_m2m()
        return obj


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ["name", "start_date", "end_date"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}


class SemesterForm(StyledModelForm):
    def validate_constraints(self):
        # "single active semester" is enforced in save() (marking one active switches the
        # others off); the per-year term uniqueness is checked in clean().
        return

    class Meta:
        model = Semester
        fields = ["academic_year", "term_number", "name", "start_date", "end_date", "is_active"]
        widgets = {"start_date": DateInput(), "end_date": DateInput()}
        help_texts = {"is_active": "Marking this semester active makes it the default on every dashboard."}

    def clean(self):
        cd = super().clean()
        ay, term = cd.get("academic_year"), cd.get("term_number")
        if ay and term:
            clash = Semester.objects.filter(academic_year=ay, term_number=term)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error("term_number", f"{ay} already has a semester number {term}.")
        return cd

    @transaction.atomic
    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.is_active:
            Semester.objects.filter(is_active=True).exclude(pk=obj.pk).update(is_active=False)
        obj.save()
        return obj


class LeaveCategoryForm(forms.ModelForm):
    class Meta:
        model = LeaveCategory
        fields = ["name", "code", "short_name", "description", "policy_note", "is_active", "sort_order", "color",
                  "quota_per_semester", "carry_forward_within_year", "carry_forward_cap", "allow_negative_balance",
                  "requires_document", "document_label", "requires_event_details", "ta_only", "allow_backdated",
                  "max_days_per_application", "route_override"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2}), "policy_note": forms.Textarea(attrs={"rows": 2}),
                   "color": forms.TextInput(attrs={"type": "color"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.is_system:
            self.fields["code"].disabled = True
            self.fields["code"].help_text = "Built-in category: the code cannot be changed."

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper().replace("-", "_")

    def clean(self):
        cd = super().clean()
        if cd.get("carry_forward_within_year") and cd.get("quota_per_semester") is None:
            self.add_error("carry_forward_within_year", "Carry-forward needs a semester quota.")
        if cd.get("quota_per_semester") is None and self.instance.pk and self.instance.ledger_entries.exists():
            self.add_error("quota_per_semester", "This category already has balance records; it must keep a quota.")
        return cd


class PortalSettingsForm(forms.ModelForm):
    class Meta:
        model = PortalSettings
        fields = ["institute_name", "portal_name", "support_contact", "max_upload_mb", "allowed_extensions",
                  "max_documents_per_application", "allow_withdrawal", "email_notifications"]


class AdjustmentForm(forms.Form):
    category = forms.ModelChoiceField(queryset=LeaveCategory.objects.filter(quota_per_semester__isnull=False))
    semester = forms.ModelChoiceField(queryset=Semester.objects.select_related("academic_year"))
    days = forms.IntegerField(min_value=-60, max_value=60, help_text="Positive to credit, negative to debit.")
    reason = forms.CharField(max_length=250, widget=forms.TextInput(attrs={"placeholder": "Mandatory — e.g. approval reference"}))


class ReassignForm(forms.Form):
    """Only people eligible for the CURRENT stage are offered; the service re-checks this."""
    approver = PersonChoiceField(queryset=User.objects.none())
    reason = forms.CharField(max_length=250)

    def __init__(self, *args, step=None, **kwargs):
        super().__init__(*args, **kwargs)
        if step is not None:
            from leaves.services.routing import eligible_stage_users
            qs = eligible_stage_users(step.stage, step.application.scholar)
            if step.assigned_to_id:
                qs = qs.exclude(pk=step.assigned_to_id)
            self.fields["approver"].queryset = qs.order_by("first_name", "last_name")
            self.fields["approver"].empty_label = "— Choose an eligible approver —"


class RouteStagesForm(forms.Form):
    stages = forms.CharField(widget=forms.HiddenInput)

    def clean_stages(self):
        values = [s for s in self.cleaned_data["stages"].split(",") if s]
        valid = set(Stage.values)
        if not values:
            raise forms.ValidationError("A route needs at least one stage.")
        if any(v not in valid for v in values) or len(set(values)) != len(values):
            raise forms.ValidationError("Each stage may appear once, and only known stages are allowed.")
        if values[-1] != Stage.DIRECTOR:
            raise forms.ValidationError("The Director must be the final stage (final approval authority).")
        return values
