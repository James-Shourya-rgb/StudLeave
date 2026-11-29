"""Deterministic test world. Every date is relative to today so the suite
passes no matter when it is run."""
from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from accounts.models import Department, HODAssignment, OfficeHolder, Profile, Role
from leaves.models import AcademicYear, LeaveCategory, Semester
from leaves.services.workflow import LeaveRequestData, submit_application
from ta.models import Course, TAAssignment

User = get_user_model()
PASSWORD = "Test-Passw0rd!"


def today():
    return timezone.localdate()


def d(offset):
    return today() + timedelta(days=offset)


def make_user(username, role, dept=None, supervisor=None, is_ta=False, roll=None, active=True):
    first, _, last = username.partition("_")
    user = User.objects.create_user(username=username, password=PASSWORD, first_name=first.title(),
                                    last_name=(last or "Tester").title(), is_active=active)
    Profile.objects.create(user=user, role=role, department=dept, supervisor=supervisor, is_ta_scholar=is_ta,
                           roll_number=roll or (f"R-{username}" if role == Role.SCHOLAR else ""))
    return user


def pdf_upload(name="certificate.pdf", size=None):
    from reportlab.pdfgen import canvas
    buf = BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(50, 750, "Test certificate")
    c.save()
    data = buf.getvalue()
    if size:
        data = data + b"0" * (size - len(data))
    return SimpleUploadedFile(name, data, content_type="application/pdf")


class World:
    """Departments, people, assignments and three academic years around today."""

    def __init__(self):
        from leaves.defaults import ensure_defaults
        ensure_defaults()  # TransactionTestCase flushes data-migration rows
        self.cse = Department.objects.create(code="CSE", name="Computer Science")
        self.ece = Department.objects.create(code="ECE", name="Electronics")
        self.admin = make_user("admin_user", Role.ADMIN)
        self.director = make_user("dir_fury", Role.DIRECTOR)
        self.doaa = make_user("doaa_albus", Role.DOAA)
        self.hod_cse = make_user("hod_cse", Role.HOD, self.cse)
        self.hod_ece = make_user("hod_ece", Role.HOD, self.ece)
        self.sup_cse = make_user("sup_cse", Role.SUPERVISOR, self.cse)
        self.sup_ece = make_user("sup_ece", Role.SUPERVISOR, self.ece)
        self.other_sup = make_user("sup_other", Role.SUPERVISOR, self.cse)
        self.fic = make_user("fic_snape", Role.FACULTY_INCHARGE, self.cse)
        self.scholar = make_user("thomas_shelby", Role.SCHOLAR, self.cse, self.sup_cse)
        self.scholar_ece = make_user("peter_parker", Role.SCHOLAR, self.ece, self.sup_ece)
        self.ta1 = make_user("arthur_morgan", Role.SCHOLAR, self.cse, self.sup_cse, is_ta=True)
        self.ta2 = make_user("bruce_wayne", Role.SCHOLAR, self.cse, self.sup_cse, is_ta=True)
        self.ta3 = make_user("diana_prince", Role.SCHOLAR, self.cse, self.sup_cse, is_ta=True)
        HODAssignment.objects.create(department=self.cse, user=self.hod_cse, start_date=d(-400))
        HODAssignment.objects.create(department=self.ece, user=self.hod_ece, start_date=d(-400))
        OfficeHolder.objects.create(office="DOAA", user=self.doaa, start_date=d(-400))
        OfficeHolder.objects.create(office="DIRECTOR", user=self.director, start_date=d(-400))

        self.ds = Course.objects.create(code="CS201", name="Data Structures", department=self.cse)
        self.os = Course.objects.create(code="CS302", name="Operating Systems", department=self.cse)
        self.ta1_ds = TAAssignment.objects.create(scholar=self.ta1, course=self.ds, faculty_in_charge=self.fic,
                                                  start_date=d(-100))
        self.ta2_ds = TAAssignment.objects.create(scholar=self.ta2, course=self.ds, faculty_in_charge=self.fic,
                                                  start_date=d(-100))
        self.ta3_os = TAAssignment.objects.create(scholar=self.ta3, course=self.os, faculty_in_charge=self.fic,
                                                  start_date=d(-100))
        self.ta1_ds.eligible_substitutes.set([self.ta2])
        self.ta2_ds.eligible_substitutes.set([self.ta1])

        # Previous, current and next academic years. Current Semester 1 contains today.
        self.ay0 = AcademicYear.objects.create(name="AY0", start_date=d(-460), end_date=d(-101))
        self.ay0_s1 = Semester.objects.create(academic_year=self.ay0, term_number=1, name="S1", start_date=d(-460), end_date=d(-281))
        self.ay0_s2 = Semester.objects.create(academic_year=self.ay0, term_number=2, name="S2", start_date=d(-280), end_date=d(-101))
        self.ay1 = AcademicYear.objects.create(name="AY1", start_date=d(-100), end_date=d(259))
        self.s1 = Semester.objects.create(academic_year=self.ay1, term_number=1, name="S1", start_date=d(-100), end_date=d(79), is_active=True)
        self.s2 = Semester.objects.create(academic_year=self.ay1, term_number=2, name="S2", start_date=d(80), end_date=d(259))
        self.ay2 = AcademicYear.objects.create(name="AY2", start_date=d(260), end_date=d(619))
        self.ay2_s1 = Semester.objects.create(academic_year=self.ay2, term_number=1, name="S1", start_date=d(260), end_date=d(439))
        self.ay2_s2 = Semester.objects.create(academic_year=self.ay2, term_number=2, name="S2", start_date=d(440), end_date=d(619))

        cats = {c.code: c for c in LeaveCategory.objects.all()}
        self.casual, self.medical, self.odl = cats["CASUAL"], cats["MEDICAL"], cats["ODL"]
        self.lwp, self.special, self.ta_leave = cats["LWP"], cats["SPECIAL_CASUAL"], cats["TA_LEAVE"]

    def request(self, category, start, end, **extra):
        data = dict(category=category, start_date=start, end_date=end,
                    reason=extra.pop("reason", "A sufficiently long reason for testing."))
        if category.requires_event_details:
            data.update(event_name="Conf", event_organizer="Org", event_venue="Venue", event_purpose="Present")
        if category.requires_document and "files" not in extra:
            data["files"] = [pdf_upload()]
        data.update(extra)
        return LeaveRequestData(**data)

    def submit(self, scholar, category, start, end, **extra):
        return submit_application(scholar, self.request(category, start, end, **extra))
