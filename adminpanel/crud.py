"""Small declarative CRUD layer for the dedicated administration portal."""
from dataclasses import dataclass, field
from typing import Callable

from django.db.models import Q
from django.urls import reverse

from accounts.models import Department, HODAssignment, OfficeHolder
from leaves.models import AcademicYear, LeaveCategory, Semester
from ta.models import Course, TAAssignment

from . import forms as f


def _d(value):
    return value.strftime("%d %b %Y") if value else "—"


def badge(text, tone):
    return {"badge": text, "tone": tone}


def active_badge(obj):
    return badge("Active", "approved") if obj.is_active else badge("Inactive", "muted")


def term_badge(obj):
    """Effective-dated records: Current / Scheduled / Ended / Inactive."""
    from django.utils import timezone
    today = timezone.localdate()
    if not obj.is_active:
        return badge("Inactive", "muted")
    if obj.start_date > today:
        return badge(f"Scheduled from {_d(obj.start_date)}", "info")
    if obj.end_date and obj.end_date < today:
        return badge("Ended", "rejected")
    return badge("Current", "approved")


@dataclass
class Section:
    key: str
    model: type
    form: type
    title: str
    singular: str
    intro: str
    columns: list  # [(label, callable(obj) -> str | badge dict)]
    search: list = field(default_factory=list)
    queryset: Callable | None = None
    filters: list = field(default_factory=list)  # [(param, label, [(value, label)], callable(qs, value))]
    toggle: bool = True
    group: str = ""

    def get_queryset(self):
        return self.queryset() if self.queryset else self.model.objects.all()

    def apply_search(self, qs, term):
        if not term or not self.search:
            return qs
        q = Q()
        for fld in self.search:
            q |= Q(**{f"{fld}__icontains": term})
        return qs.filter(q)

    def list_url(self):
        return reverse("adminpanel:crud_list", args=[self.key])


def _subs(obj):
    names = [u.get_full_name() for u in obj.eligible_substitutes.all()]
    return ", ".join(names) or "—"


SECTIONS = {s.key: s for s in [
    Section(
        key="departments", model=Department, form=f.DepartmentForm, title="Departments", singular="department",
        intro="Departments decide which Head of Department reviews a scholar's application.",
        columns=[("Code", lambda o: o.code), ("Name", lambda o: o.name),
                 ("Current HOD", lambda o: o.current_hod.get_full_name() if o.current_hod else badge("No HOD", "rejected")),
                 ("Members", lambda o: str(o.members.count())), ("Status", active_badge)],
        search=["code", "name"], group="People & structure"),
    Section(
        key="hods", model=HODAssignment, form=f.HODAssignmentForm, title="HOD assignments", singular="HOD assignment",
        intro="Each department has its own Head of Department. Applications reach the HOD of the scholar's department "
              "whose term is current on that day; expired or future terms receive nothing.",
        queryset=lambda: HODAssignment.objects.select_related("department", "user"),
        columns=[("Department", lambda o: str(o.department)), ("HOD", lambda o: o.user.get_full_name()),
                 ("From", lambda o: _d(o.start_date)), ("To", lambda o: _d(o.end_date)), ("Status", term_badge)],
        search=["department__name", "user__first_name", "user__last_name"], group="Approval structure"),
    Section(
        key="offices", model=OfficeHolder, form=f.OfficeHolderForm, title="DOAA & Director",
        singular="office holder",
        intro="The DOAA and the Director are institute-level stages in every approval route. Only the holder whose "
              "term is current receives applications; you can schedule a handover in advance.",
        queryset=lambda: OfficeHolder.objects.select_related("user"),
        columns=[("Office", lambda o: o.get_office_display()), ("Holder", lambda o: o.user.get_full_name()),
                 ("From", lambda o: _d(o.start_date)), ("To", lambda o: _d(o.end_date)), ("Status", term_badge)],
        group="Approval structure"),
    Section(
        key="courses", model=Course, form=f.CourseForm, title="Courses / subjects", singular="course",
        intro="Courses that Teaching Assistants are assigned to. Substitutes must share the same course.",
        queryset=lambda: Course.objects.select_related("department"),
        columns=[("Code", lambda o: o.code), ("Course", lambda o: o.name), ("Department", lambda o: str(o.department)),
                 ("Active TAs", lambda o: str(o.ta_assignments.filter(is_active=True).count())), ("Status", active_badge)],
        search=["code", "name"], group="Teaching assistants"),
    Section(
        key="ta-assignments", model=TAAssignment, form=f.TAAssignmentForm, title="TA assignments",
        singular="TA assignment",
        intro="Link TA scholars to a course and a Faculty In-charge, and choose who may substitute for them. "
              "TA Leave must fall inside the assignment period, and a substitute's own assignment must cover "
              "the same dates. Scholars never type these details into the leave form.",
        queryset=lambda: TAAssignment.objects.select_related("scholar", "course", "faculty_in_charge").prefetch_related("eligible_substitutes"),
        columns=[("Scholar", lambda o: o.scholar.get_full_name()), ("Course", lambda o: o.course.code),
                 ("Faculty In-charge", lambda o: o.faculty_in_charge.get_full_name()),
                 ("Eligible substitutes", _subs), ("Primary", lambda o: "Yes" if o.is_primary else "No"),
                 ("Period", lambda o: f"{_d(o.start_date)} – {_d(o.end_date) if o.end_date else 'ongoing'}"),
                 ("Status", term_badge)],
        search=["scholar__first_name", "scholar__last_name", "course__code", "course__name"],
        filters=[("active", "Status", [("1", "Active"), ("0", "Inactive")],
                  lambda qs, v: qs.filter(is_active=(v == "1")))],
        group="Teaching assistants"),
    Section(
        key="years", model=AcademicYear, form=f.AcademicYearForm, title="Academic years", singular="academic year",
        intro="Carry-forward of unused leave happens only inside one academic year.",
        columns=[("Year", lambda o: o.name), ("Starts", lambda o: _d(o.start_date)), ("Ends", lambda o: _d(o.end_date)),
                 ("Semesters", lambda o: str(o.semesters.count()))],
        toggle=False, group="Calendar & policy"),
    Section(
        key="semesters", model=Semester, form=f.SemesterForm, title="Semesters", singular="semester",
        intro="Semester dates decide which balance a leave day is charged to. Applications that cross a boundary "
              "are split automatically.",
        queryset=lambda: Semester.objects.select_related("academic_year"),
        columns=[("Academic year", lambda o: o.academic_year.name), ("No.", lambda o: str(o.term_number)),
                 ("Name", lambda o: o.name), ("Starts", lambda o: _d(o.start_date)), ("Ends", lambda o: _d(o.end_date)),
                 ("Default", lambda o: badge("Active semester", "info") if o.is_active else "")],
        toggle=False, group="Calendar & policy"),
    Section(
        key="categories", model=LeaveCategory, form=f.LeaveCategoryForm, title="Leave categories & policies",
        singular="leave category",
        intro="Every rule here is configurable. Values marked as demo assumptions should be confirmed with the institute.",
        columns=[("Category", lambda o: o.name), ("Quota / semester", lambda o: f"{o.quota_per_semester} days" if o.tracks_balance else "No quota"),
                 ("Carry forward", lambda o: ("Within year" + (f" (max {o.carry_forward_cap})" if o.carry_forward_cap else "")) if o.carry_forward_within_year else "—"),
                 ("Document", lambda o: "Required" if o.requires_document else "Optional"),
                 ("TA only", lambda o: badge("TA only", "info") if o.ta_only else ""),
                 ("Status", active_badge)],
        search=["name", "code"], group="Calendar & policy"),
]}
