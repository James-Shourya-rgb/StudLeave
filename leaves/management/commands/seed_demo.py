"""Populate the database with fictional demo data.

Safe to rerun: people, departments, assignments and semesters are matched by
natural keys and updated in place; sample applications are identified by
(scholar, category, start date) and created only once. Passwords of existing
accounts are NOT changed unless --reset-passwords is given.

Every sample application is created through the real workflow services, so
balances, ledger rows, timelines and notifications are exactly what the portal
would produce in normal use.

    python manage.py seed_demo                 # create / top up demo data
    python manage.py seed_demo --fresh         # wipe ALL data and rebuild the demo
    python manage.py seed_demo --reset-passwords
"""
import shutil
from contextlib import contextmanager
from datetime import date, datetime, time
from io import BytesIO

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Department, HODAssignment, OfficeHolder, Profile, Role
from audit.models import AuditLog
from leaves.defaults import ensure_defaults
from leaves.models import AcademicYear, LeaveApplication, LeaveCategory, LedgerEntry, Semester
from leaves.services.workflow import LeaveRequestData, adjust_balance, decide, submit_application, withdraw
from notifications.models import Notification
from ta.models import Course, TAAssignment

User = get_user_model()

DEMO_PASSWORD = "StudLeave@2026"
ADMIN_USERNAME = "T031"
ADMIN_PASSWORD = "StudLeaveAdmin@2026"

DEPARTMENTS = [
    ("CSE", "Computer Science and Engineering"),
    ("ECE", "Electronics and Communication Engineering"),
    ("ME", "Mechanical-Mechatronics Engineering"),
    ("MTH", "Mathematics"),
]

# username, first, last, role, dept, designation / roll, supervisor, is_ta
PEOPLE = [
    # Institute authorities
    ("nick.fury", "Nick", "Fury", Role.DIRECTOR, None, "Director", None, False),
    ("albus.dumbledore", "Albus", "Dumbledore", Role.DOAA, None, "Dean of Academic Affairs", None, False),
    # Heads of department (one per department)
    ("michael.corleone", "Michael", "Corleone", Role.HOD, "CSE", "Professor & Head", None, False),
    ("miranda.priestly", "Miranda", "Priestly", Role.HOD, "ECE", "Professor & Head", None, False),
    ("tony.stark", "Tony", "Stark", Role.HOD, "ME", "Professor & Head", None, False),
    ("minerva.mcgonagall", "Minerva", "McGonagall", Role.HOD, "MTH", "Professor & Head", None, False),
    # Thesis supervisors
    ("harvey.specter", "Harvey", "Specter", Role.SUPERVISOR, "CSE", "Professor", None, False),
    ("faculty1", "James", "Gordon", Role.SUPERVISOR, "CSE", "Associate Professor", None, False),
    ("jessica.pearson", "Jessica", "Pearson", Role.SUPERVISOR, "ECE", "Professor", None, False),
    ("alfred.pennyworth", "Alfred", "Pennyworth", Role.SUPERVISOR, "ECE", "Associate Professor", None, False),
    ("emmett.brown", "Emmett", "Brown", Role.SUPERVISOR, "ME", "Professor", None, False),
    # Faculty In-charge (courses with TAs)
    ("severus.snape", "Severus", "Snape", Role.FACULTY_INCHARGE, "CSE", "Assistant Professor", None, False),
    ("sheldon.cooper", "Sheldon", "Cooper", Role.FACULTY_INCHARGE, "ECE", "Assistant Professor", None, False),
    # PhD scholars
    ("thomas.shelby", "Thomas", "Shelby", Role.SCHOLAR, "CSE", "PHD2024CS001", "harvey.specter", False),
    ("arthur.morgan", "Arthur", "Morgan", Role.SCHOLAR, "CSE", "PHD2024CS002", "harvey.specter", True),
    ("bruce.wayne", "Bruce", "Wayne", Role.SCHOLAR, "CSE", "PHD2023CS004", "faculty1", True),
    ("student1", "Clark", "Kent", Role.SCHOLAR, "CSE", "PHD2025CS007", "faculty1", False),
    ("peter.parker", "Peter", "Parker", Role.SCHOLAR, "ECE", "PHD2024EC003", "jessica.pearson", True),
    ("diana.prince", "Diana", "Prince", Role.SCHOLAR, "ECE", "PHD2025EC005", "alfred.pennyworth", True),
    ("john.wick", "John", "Wick", Role.SCHOLAR, "ME", "PHD2024ME002", "emmett.brown", False),
    ("ellen.ripley", "Ellen", "Ripley", Role.SCHOLAR, "ME", "PHD2026ME001", "emmett.brown", False),
]

COURSES = [("CS201", "Data Structures", "CSE"), ("CS302", "Operating Systems", "CSE"),
           ("EC205", "Signals and Systems", "ECE")]

# scholar, course, faculty in charge, substitutes, primary, active, start, end
TA_ASSIGNMENTS = [
    ("arthur.morgan", "CS201", "severus.snape", ["bruce.wayne"], True, True, date(2026, 7, 1), None),
    ("bruce.wayne", "CS201", "severus.snape", ["arthur.morgan"], True, True, date(2026, 7, 1), None),
    ("bruce.wayne", "CS302", "severus.snape", [], False, False, date(2026, 1, 1), date(2026, 5, 31)),
    ("peter.parker", "EC205", "sheldon.cooper", ["diana.prince"], True, True, date(2026, 7, 1), None),
    ("diana.prince", "EC205", "sheldon.cooper", ["peter.parker"], True, True, date(2026, 7, 1), None),
]

YEARS = [
    ("2025-26", date(2025, 7, 1), date(2026, 6, 30),
     [(1, "Semester 1 (Odd)", date(2025, 7, 1), date(2025, 12, 31)),
      (2, "Semester 2 (Even)", date(2026, 1, 1), date(2026, 6, 30))]),
    ("2026-27", date(2026, 7, 1), date(2027, 6, 30),
     [(1, "Semester 1 (Odd)", date(2026, 7, 1), date(2026, 12, 31)),
      (2, "Semester 2 (Even)", date(2027, 1, 1), date(2027, 6, 30))]),
]
ACTIVE_SEMESTER = ("2026-27", 1)


def at(d, hh=10, mm=0):
    return timezone.make_aware(datetime.combine(d, time(hh, mm)))


# key fields: scholar, category, start. "actions": list of (action, date, comments).
SAMPLE_APPLICATIONS = [
    dict(scholar="thomas.shelby", category="CASUAL", start=date(2026, 3, 9), end=date(2026, 3, 13),
         reason="Attending my sister's wedding in Birmingham and helping the family with arrangements.",
         submitted=date(2026, 2, 20),
         actions=[("RECOMMEND", date(2026, 2, 21), "Fine — research milestones are on track."),
                  ("RECOMMEND", date(2026, 2, 23), ""), ("RECOMMEND", date(2026, 2, 24), ""),
                  ("APPROVE", date(2026, 2, 25), "Approved.")]),
    dict(scholar="thomas.shelby", category="CASUAL", start=date(2026, 8, 17), end=date(2026, 8, 19),
         reason="Family function at home town; will continue literature review remotely.",
         submitted=date(2026, 8, 5),
         actions=[("RECOMMEND", date(2026, 8, 6), "Recommended."), ("RECOMMEND", date(2026, 8, 7), ""),
                  ("RECOMMEND", date(2026, 8, 8), "Forwarded."), ("APPROVE", date(2026, 8, 10), "Approved.")]),
    dict(scholar="bruce.wayne", category="CASUAL", start=date(2026, 9, 7), end=date(2026, 9, 8),
         reason="Personal work at the Wayne family estate that needs my presence.",
         submitted=date(2026, 8, 28),
         actions=[("RECOMMEND", date(2026, 8, 29), "Lab sessions covered by Arthur."),
                  ("RECOMMEND", date(2026, 8, 31), ""), ("RECOMMEND", date(2026, 9, 1), ""),
                  ("APPROVE", date(2026, 9, 2), "Approved.")]),
    dict(scholar="student1", category="MEDICAL", start=date(2026, 9, 14), end=date(2026, 9, 16),
         reason="Viral fever; advised three days of rest by the campus medical officer.",
         submitted=date(2026, 9, 17), document="Medical certificate (fictional demo document)",
         actions=[("RECOMMEND", date(2026, 9, 17), "Certificate seen."), ("RECOMMEND", date(2026, 9, 18), ""),
                  ("RECOMMEND", date(2026, 9, 21), ""), ("APPROVE", date(2026, 9, 22), "Approved. Get well soon.")]),
    dict(scholar="peter.parker", category="ODL", start=date(2026, 9, 21), end=date(2026, 9, 24),
         reason="Presenting our accepted paper on adaptive filtering at a national symposium.",
         submitted=date(2026, 9, 3), event_name="Indian Signal Processing Symposium 2026 (fictional)",
         event_organizer="Demo Institute of Technology", event_venue="Bengaluru",
         event_purpose="Oral presentation of accepted paper", document="Paper acceptance letter (demo)",
         actions=[("RECOMMEND", date(2026, 9, 4), "Diana will take the EC205 tutorials."),
                  ("RECOMMEND", date(2026, 9, 7), "Good opportunity for the department."),
                  ("RECOMMEND", date(2026, 9, 8), ""), ("APPROVE", date(2026, 9, 10), "Approved as on-duty leave.")]),
    dict(scholar="student1", category="CASUAL", start=date(2026, 10, 5), end=date(2026, 10, 9),
         reason="Planned trip home during the festive week.", submitted=date(2026, 9, 25),
         actions=[("RECOMMEND", date(2026, 9, 26), ""),
                  ("REJECT", date(2026, 9, 28), "Dates coincide with the department's research progress review on "
                                                "7 October, which all scholars must attend. Please apply for "
                                                "different dates.")]),
    dict(scholar="diana.prince", category="ODL", start=date(2026, 8, 24), end=date(2026, 8, 26),
         reason="Invited to a hands-on workshop on wireless testbeds.", submitted=date(2026, 8, 10),
         event_name="Wireless Testbed Workshop (fictional)", event_organizer="Themyscira Research Centre",
         event_venue="Chennai", event_purpose="Hands-on training relevant to thesis experiments",
         actions=[("RECOMMEND", date(2026, 8, 11), ""), ("RECOMMEND", date(2026, 8, 12), ""),
                  ("REJECT", date(2026, 8, 14), "The workshop overlaps the mid-semester examinations, when TA "
                                                "invigilation duty is mandatory.")]),
    dict(scholar="john.wick", category="CASUAL", start=date(2026, 10, 12), end=date(2026, 10, 13),
         reason="Personal errand in Jaipur city that needs two days.", submitted=date(2026, 10, 1),
         withdraw=(date(2026, 10, 3), "Plans changed; no longer needed.")),
    dict(scholar="arthur.morgan", category="TA_LEAVE", start=date(2026, 10, 19), end=date(2026, 10, 20),
         reason="Need to travel for a family matter; tutorials will be covered by my substitute.",
         submitted=date(2026, 10, 9), substitute="bruce.wayne",
         actions=[("RECOMMEND", date(2026, 10, 10), "Bruce has agreed to take both tutorials."),
                  ("RECOMMEND", date(2026, 10, 12), ""), ("RECOMMEND", date(2026, 10, 13), ""),
                  ("APPROVE", date(2026, 10, 14), "Approved.")]),
    dict(scholar="peter.parker", category="SPECIAL_CASUAL", start=date(2026, 11, 30), end=date(2026, 12, 1),
         reason="Representing the institute's research club at an inter-college science outreach event.",
         submitted=date(2026, 11, 2),
         actions=[("RECOMMEND", date(2026, 11, 3), ""), ("RECOMMEND", date(2026, 11, 4), "Recommended."),
                  ("RECOMMEND", date(2026, 11, 6), "Recommended for the Director's approval.")]),
    dict(scholar="john.wick", category="LWP", start=date(2026, 12, 7), end=date(2026, 12, 18),
         reason="Extended family responsibility; requesting leave without stipend for two weeks.",
         submitted=date(2026, 11, 5), actions=[("RECOMMEND", date(2026, 11, 7), "Supervisor has no objection.")]),
    dict(scholar="thomas.shelby", category="CASUAL", start=date(2026, 11, 24), end=date(2026, 11, 26),
         reason="Attending a close friend's engagement ceremony.", submitted=date(2026, 11, 10),
         actions=[("RECOMMEND", date(2026, 11, 11), "Recommended.")]),
    dict(scholar="arthur.morgan", category="ODL", start=date(2026, 11, 25), end=date(2026, 11, 28),
         reason="Selected to attend a winter school on graph algorithms; relevant to my thesis.",
         submitted=date(2026, 11, 6), event_name="Winter School on Graph Algorithms (fictional)",
         event_organizer="Blackwater University", event_venue="Pune",
         event_purpose="Training programme directly related to thesis chapter 3",
         actions=[("RECOMMEND", date(2026, 11, 7), "Tutorials adjusted with Bruce."),
                  ("RECOMMEND", date(2026, 11, 10), "")]),
    dict(scholar="thomas.shelby", category="CASUAL", start=date(2026, 12, 29), end=date(2027, 1, 3),
         reason="Year-end visit to family; spans the semester change.", submitted=date(2026, 11, 13)),
    dict(scholar="bruce.wayne", category="TA_LEAVE", start=date(2026, 11, 23), end=date(2026, 11, 24),
         reason="Need two days off TA duty for a company board meeting.", submitted=date(2026, 11, 14),
         substitute="arthur.morgan"),
    dict(scholar="john.wick", category="MEDICAL", start=date(2026, 11, 11), end=date(2026, 11, 14),
         reason="Minor injury during sports; doctor advised rest.", submitted=date(2026, 11, 14),
         document="Doctor's note (fictional demo document)"),
    dict(scholar="diana.prince", category="LWP", start=date(2026, 12, 14), end=date(2026, 12, 20),
         reason="Personal commitments abroad; requesting leave without stipend.", submitted=date(2026, 11, 14)),
    dict(scholar="arthur.morgan", category="CASUAL", start=date(2026, 12, 21), end=date(2026, 12, 23),
         reason="Short personal leave before the winter break.", submitted=date(2026, 11, 15)),
]

ADJUSTMENT_REASON = "Compensatory credit for weekend invigilation duty on 1 Nov 2026 (demo record)"


def demo_pdf(title):
    from reportlab.lib.pagesizes import A5
    from reportlab.pdfgen import canvas
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A5)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(40, 520, title)
    c.setFont("Helvetica", 10)
    c.drawString(40, 495, "FICTIONAL DOCUMENT GENERATED FOR THE STUDLEAVE DEMO.")
    c.drawString(40, 480, "Not a real certificate. No real person is described.")
    c.save()
    return buf.getvalue()


@contextmanager
def backdated(when):
    """Give notifications and audit rows created inside the block a realistic timestamp."""
    n0 = Notification.objects.order_by("-id").values_list("id", flat=True).first() or 0
    a0 = AuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0
    yield
    Notification.objects.filter(id__gt=n0).update(created_at=when)
    AuditLog.objects.filter(id__gt=a0).update(timestamp=when)


class Command(BaseCommand):
    help = "Create or update fictional demo users, assignments, semesters and sample leave applications."

    def add_arguments(self, parser):
        parser.add_argument("--fresh", action="store_true", help="Delete ALL data (and uploaded files) first.")
        parser.add_argument("--reset-passwords", action="store_true",
                            help="Reset every demo account to the documented demo password.")

    def handle(self, *args, fresh=False, reset_passwords=False, **options):
        if fresh:
            call_command("flush", interactive=False, verbosity=0)
            shutil.rmtree(settings.PRIVATE_MEDIA_ROOT / "leave_documents", ignore_errors=True)
            self.stdout.write("Existing data removed.")
        with transaction.atomic():
            ensure_defaults()
            users = self._people(reset_passwords)
            self._structure(users)
            self._calendar()
            self._ta(users)
        created = self._applications(users)
        self._adjustment(users)
        self._tidy_notifications()
        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready: {User.objects.count()} accounts, {LeaveApplication.objects.count()} applications "
            f"({created} new). Demo password: {DEMO_PASSWORD} · Admin: {ADMIN_USERNAME} / {ADMIN_PASSWORD}"))

    # -- people -------------------------------------------------------------
    def _people(self, reset_passwords):
        depts = {}
        for code, name in DEPARTMENTS:
            dept, _ = Department.objects.get_or_create(code=code, defaults={"name": name})
            if dept.name != name:
                dept.name = name
                dept.save(update_fields=["name"])
            depts[code] = dept

        admin, created = User.objects.get_or_create(username=ADMIN_USERNAME, defaults={
            "first_name": "Portal", "last_name": "Administrator", "email": "admin.demo@example.com"})
        if created or reset_passwords:
            admin.set_password(ADMIN_PASSWORD)
        admin.is_active = True
        admin.save()
        Profile.objects.update_or_create(user=admin, defaults={"role": Role.ADMIN, "designation": "Academic Office"})

        users = {ADMIN_USERNAME: admin}
        for username, first, last, role, dept, extra, _sup, _ta in PEOPLE:
            user, created = User.objects.get_or_create(username=username, defaults={
                "first_name": first, "last_name": last,
                "email": f"{username.replace('.', '_')}.demo@example.com"})
            if created or reset_passwords:
                user.set_password(DEMO_PASSWORD)
            user.first_name, user.last_name, user.is_active = first, last, True
            user.save()
            defaults = {"role": role, "department": depts.get(dept)}
            if role == Role.SCHOLAR:
                defaults.update({"roll_number": extra, "programme": "Ph.D.", "designation": "",
                                 "enrollment_date": date(int(extra[3:7]), 7, 20)})
            else:
                defaults.update({"designation": extra, "roll_number": ""})
            Profile.objects.update_or_create(user=user, defaults=defaults)
            users[username] = user
        for username, *_rest in PEOPLE:
            sup, is_ta = _rest[-2], _rest[-1]
            if users[username].profile.role == Role.SCHOLAR:
                p = users[username].profile
                p.supervisor = users[sup]
                p.is_ta_scholar = is_ta
                p.save(update_fields=["supervisor", "is_ta_scholar"])
        self.depts = depts
        return users

    def _structure(self, users):
        for username, *_r in PEOPLE:
            u = users[username]
            if u.profile.role == Role.HOD:
                dept = u.profile.department
                current = HODAssignment.objects.filter(department=dept).effective().first()
                if current is None and not HODAssignment.objects.filter(department=dept, user=u).exists():
                    HODAssignment.objects.create(department=dept, user=u, start_date=date(2025, 7, 1))
            if u.profile.role in (Role.DOAA, Role.DIRECTOR):
                if not OfficeHolder.objects.filter(office=u.profile.role).effective().exists() and \
                        not OfficeHolder.objects.filter(office=u.profile.role, user=u).exists():
                    OfficeHolder.objects.create(office=u.profile.role, user=u, start_date=date(2025, 7, 1))

    def _calendar(self):
        for name, start, end, sems in YEARS:
            ay, _ = AcademicYear.objects.get_or_create(name=name, defaults={"start_date": start, "end_date": end})
            for term, sname, s, e in sems:
                Semester.objects.get_or_create(academic_year=ay, term_number=term,
                                               defaults={"name": sname, "start_date": s, "end_date": e})
        if not Semester.objects.filter(is_active=True).exists():
            Semester.objects.filter(academic_year__name=ACTIVE_SEMESTER[0], term_number=ACTIVE_SEMESTER[1]).update(is_active=True)

    def _ta(self, users):
        courses = {}
        for code, name, dept in COURSES:
            courses[code], _ = Course.objects.get_or_create(code=code, defaults={"name": name, "department": self.depts[dept]})
        for scholar, course, fic, subs, primary, active, start, end in TA_ASSIGNMENTS:
            obj = TAAssignment.objects.filter(scholar=users[scholar], course=courses[course]).first()
            if obj is None:
                obj = TAAssignment.objects.create(scholar=users[scholar], course=courses[course],
                                                  faculty_in_charge=users[fic], is_primary=primary,
                                                  is_active=active, start_date=start, end_date=end)
            obj.eligible_substitutes.set([users[s] for s in subs])

    # -- applications -------------------------------------------------------
    def _applications(self, users):
        created = 0
        cats = {c.code: c for c in LeaveCategory.objects.all()}
        for spec in sorted(SAMPLE_APPLICATIONS, key=lambda s: s["submitted"]):
            scholar = users[spec["scholar"]]
            category = cats[spec["category"]]
            if LeaveApplication.objects.filter(scholar=scholar, category=category, start_date=spec["start"]).exists():
                continue
            files = []
            if spec.get("document"):
                files = [SimpleUploadedFile(f"{spec['category'].lower()}-{spec['scholar']}.pdf",
                                            demo_pdf(spec["document"]), content_type="application/pdf")]
            ta_assignment = None
            if category.ta_only:
                ta_assignment = TAAssignment.objects.get(scholar=scholar, is_active=True, is_primary=True)
            data = LeaveRequestData(
                category=category, start_date=spec["start"], end_date=spec["end"], reason=spec["reason"],
                contact_phone="+91 90000 0000" + str(len(spec["scholar"]) % 10),
                address_during_leave="Address on file (demo)", event_name=spec.get("event_name", ""),
                event_organizer=spec.get("event_organizer", ""), event_venue=spec.get("event_venue", ""),
                event_purpose=spec.get("event_purpose", ""), ta_assignment=ta_assignment,
                substitute=users[spec["substitute"]] if spec.get("substitute") else None, files=files,
                file_description=spec.get("document", ""))
            when = at(spec["submitted"], 9, 30)
            with transaction.atomic():
                with backdated(when):
                    app = submit_application(scholar, data, as_of=spec["submitted"], now=when)
                for i, (action, day, comments) in enumerate(spec.get("actions", [])):
                    step = app.steps.get(status="PENDING")
                    moment = at(day, 11 + i % 5, 15)
                    with backdated(moment):
                        decide(step.pk, step.assigned_to, action, comments, now=moment)
                if spec.get("withdraw"):
                    day, why = spec["withdraw"]
                    moment = at(day, 16, 0)
                    with backdated(moment):
                        withdraw(app.pk, scholar, why, now=moment)
            created += 1
        return created

    def _adjustment(self, users):
        scholar = users["student1"]
        if LedgerEntry.objects.filter(scholar=scholar, entry_type=LedgerEntry.Type.ADJUST, reason=ADJUSTMENT_REASON).exists():
            return
        sem = Semester.objects.get(academic_year__name="2026-27", term_number=1)
        moment = at(date(2026, 11, 3), 15, 0)
        with backdated(moment):
            adjust_balance(scholar, LeaveCategory.objects.get(code="CASUAL"), sem, 2, ADJUSTMENT_REASON,
                           users[ADMIN_USERNAME], now=moment)

    def _tidy_notifications(self):
        # Older notifications are shown as already read so that the unread badge reflects recent activity.
        cutoff = timezone.now() - timezone.timedelta(days=10)
        Notification.objects.filter(created_at__lt=cutoff).update(is_read=True)
