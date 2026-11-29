# StudLeave — LNMIIT PhD Scholar Leave Management Portal

A complete Django web application for PhD scholar leave at LNMIIT: applications, sequential approvals
(Supervisor / Faculty In-charge → HOD → DOAA → Director), ledger-based leave balances, a separate TA module,
role dashboards, a dedicated administration portal, PDFs, reports, notifications and an audit trail.

All people in the demo database are **fictional** characters; e-mail addresses use `example.com`.

---

## 1. Quick start

Requires **Python 3.12+** (Django 6.x).

**Windows** – double-click `setup_windows.bat` (or run it from a terminal in this folder).

**macOS / Linux** – `./setup.sh`

**Manual**

```bash
python -m venv venv
venv\Scripts\activate            # Windows   (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open <http://127.0.0.1:8000/>. The ZIP also ships a ready, migrated and seeded `db.sqlite3`, so
`migrate` and `seed_demo` will simply report that everything is already in place.

* Start over with a clean demo: `python manage.py seed_demo --fresh` (deletes **all** data first).
* Reset every demo password: `python manage.py seed_demo --reset-passwords`.
* The seed command is idempotent – rerunning it never duplicates accounts, assignments or applications.

## 2. Demo accounts

| Role | Username | Password |
|---|---|---|
| **Administrator** | `T031` | `StudLeaveAdmin@2026` |
| All other accounts | see below | `StudLeave@2026` |

On the sign-in page (development mode only) the “Demo accounts” panel lists every account and fills the form for you.

| Role | Accounts |
|---|---|
| Director | `nick.fury` |
| DOAA | `albus.dumbledore` |
| HOD | `michael.corleone` (CSE), `miranda.priestly` (ECE), `tony.stark` (ME), `minerva.mcgonagall` (Mathematics) |
| Thesis Supervisor | `harvey.specter` (CSE), `faculty1` – James Gordon (CSE), `jessica.pearson` (ECE), `alfred.pennyworth` (ECE), `emmett.brown` (ME) |
| Faculty In-charge | `severus.snape` (CS201 Data Structures, CS302 OS), `sheldon.cooper` (EC205 Signals & Systems) |
| PhD scholar – regular | `thomas.shelby` (CSE), `student1` – Clark Kent (CSE), `john.wick` (ME), `ellen.ripley` (ME, no applications yet) |
| PhD scholar – **TA** | `arthur.morgan` & `bruce.wayne` (CS201, substitutes for each other), `peter.parker` & `diana.prince` (EC205, substitutes for each other) |

### Suggested 5-minute demo
1. **thomas.shelby** – dashboard shows 15 quota − 3 used − 6 reserved = **6 available**; open LV‑2026‑00014, which crosses
   the semester boundary (3 days charged to each semester). Apply for a new Casual Leave and watch the live summary.
2. **harvey.specter** → recommend it. **michael.corleone** (CSE HOD) → note **miranda.priestly** (ECE HOD) never sees it.
3. **albus.dumbledore** → recommend. **nick.fury** → final approval; Thomas's balance drops and he gets a notification.
4. **bruce.wayne** – apply for **TA Leave**: course and Faculty In-charge are automatic; only Arthur is offered as substitute.
   Log in as **thomas.shelby** – TA Leave is not offered at all (and a hand-crafted POST is refused by the server).
5. **severus.snape** – the Faculty In-charge queue shows the substitute TA for each request.
6. **T031** – overview, TA assignments, HOD assignments, approval-workflow editor, balance adjustment, reports (CSV/PDF), audit log.

### Demo applications included
Approved Casual (incl. one in the previous academic year), Pending Casual (at Supervisor and at HOD, one spanning two
semesters), Rejected Casual (at HOD, with reason), Approved & Pending Medical (with fictional certificates), Approved
ODL (TA route) & Pending ODL (at DOAA), Rejected ODL (at DOAA), Pending LWP (at HOD and at Faculty In-charge),
Special Casual Leave waiting for the **Director**, Approved and Pending **TA Leave** with substitutes, a Withdrawn
application, and a manual balance adjustment.

## 3. What is implemented

**Roles & dashboards** – Scholar (balance, apply, track, history, withdraw, PDF), Thesis Supervisor, Faculty In-charge
(TA cover visible), department-wise HOD (only own department), DOAA (search/filter), Director (final decision),
Administrator (dedicated portal – Django's built-in admin is not installed).

**Workflow** – Regular route `Scholar → Supervisor → HOD → DOAA → Director`; TA route `Scholar → Faculty In-charge →
HOD → DOAA → Director` (used for every application of a TA scholar and always for TA Leave). Strictly sequential;
only the assigned person can act; rejection needs a reason and ends the route; duplicate/late/foreign decisions are
refused; each decision stores approver, role, time and comments. Routes are editable by the administrator and
in-flight applications keep the route they started with. Approvers are resolved when a stage becomes active; if
nobody is configured (or the person is deactivated) the admin is alerted and can reassign the stage.

**Effective dates** – HOD assignments, DOAA/Director office-holders and TA assignments count only when they are
marked active **and** today lies between their start and end dates (blank end = open-ended). Expired or
not-yet-started holders never receive applications, lose HOD/office visibility, and cannot decide an application
still sitting with them (the overview flags it for reassignment). A handover can be scheduled in advance: saving a
new holder who starts later automatically ends the current holder's term the day before; other overlaps are refused.

**Stage-specific reassignment** – the administrator can move only the *current* stage, and only to someone
eligible for that stage (checked in the service layer; the dropdown is pre-filtered):
Thesis Supervisor stage → an active Thesis Supervisor (or the scholar's configured supervisor);
Faculty In-charge stage → an active Faculty In-charge; HOD stage → the current HOD of the scholar's department;
DOAA / Director stage → the current office-holder. If nobody else is eligible the portal says so and explains which
assignment to update first.

**Leave accounting** – calendar days inclusive of weekends; per-semester quota with carry-forward inside the academic
year and reset each new year; pending requests **reserve** days; rejection/withdrawal **release** them; Director
approval **deducts** them; boundary-crossing requests are split per semester; balances can never go negative (unless a
category is configured to allow it) – including protection of Semester 2 bookings that depend on carry-forward;
manual adjustments need a reason. Every figure is derived from the append-only `LedgerEntry` table and shown with
its records.

**TA module** – courses, TA assignments (scholar, course, Faculty In-charge, primary flag, period, active state),
eligible substitutes that must be active TAs of the **same course**. TA Leave is enforced server-side; the assignment is
taken automatically and must be valid for the **entire** leave period; the substitute's own assignment for that course
must also cover the entire period (a period split across two assignments is not accepted); substitutes on leave on the
same dates are refused; substitutes are notified. Other leave of a TA scholar goes to the Faculty In-charge of the
assignment that is effective on the day the stage opens.

**Documents & PDFs** – uploads checked for extension, size and real file signature, stored under random names outside
the web root and served only through a permission-checked view. ReportLab PDFs for applications (with full approval
record) and every report.

**Reports** – scholar-wise, department-wise, category, pending, approved/rejected, TA assignments, balances; filterable;
HTML / CSV / PDF.

**Notifications** – in-app with unread counts; optional email (console backend by default; works without email).

**Security** – Django auth with hashed passwords, login throttling, inactive-account handling (also mid-session),
role and department scoping on every view, CSRF, safe redirects, private file storage, CSV formula-injection guard,
append-only audit log (logins, failures, changes, decisions, downloads, denied access).

## 4. Project layout

```
config/        settings (env-driven: SQLite by default, PostgreSQL via STUDLEAVE_DB_* variables)
core/          portal settings, permissions/scoping, middleware, template tags, help/error pages
accounts/      Department, Profile (role), HODAssignment, OfficeHolder (DOAA/Director), login/profile
leaves/        semesters, categories, routes, applications, steps, ledger
  services/    balance.py · routing.py · workflow.py · documents.py   ← all business rules live here
  pdf.py       ReportLab output        management/commands/seed_demo.py
ta/            Course, TAAssignment
notifications/ audit/  adminpanel/ (dedicated admin portal + reports)
templates/ static/     UI (no external CSS/JS/fonts — works offline)
tests/         159 automated tests incl. 5 Playwright browser tests
```

PostgreSQL: `pip install psycopg`, then set `STUDLEAVE_DB_ENGINE=postgresql`, `STUDLEAVE_DB_NAME`, `STUDLEAVE_DB_USER`,
`STUDLEAVE_DB_PASSWORD`, `STUDLEAVE_DB_HOST`. For any deployment set `STUDLEAVE_DEBUG=0`,
`STUDLEAVE_SECRET_KEY`, `STUDLEAVE_ALLOWED_HOSTS` (the demo-accounts panel disappears automatically when DEBUG is off).

## 5. Tests

### Run everything (including the 5 browser tests)

```bash
# 1. inside the activated virtual environment
pip install -r requirements-dev.txt          # = requirements.txt + playwright
# 2. download the Chromium browser Playwright drives (one-time, ~150 MB)
python -m playwright install chromium
#    Linux CI / fresh servers may also need system libraries:
#    python -m playwright install --with-deps chromium
# 3. run the whole suite with per-test output
python manage.py test -v 2
```

* Without step 1–2 the 5 browser tests are **skipped** automatically (reported as `skipped=5`); the other 154 still run.
* Run only the browser tests: `python manage.py test tests.test_browser -v 2`
* Checks: `python manage.py check` and `python manage.py makemigrations --check --dry-run`

### Last verified run (this build, Playwright 1.63 / Chromium, Python 3.13, Django 6.1.2)

**159 run · 159 passed · 0 failed · 0 skipped** (including all 5 browser tests). `manage.py check`: no issues.
`makemigrations --check`: no changes. All migrations applied to the bundled demo database.

| Module | Tests | Covers |
|---|---|---|
| test_accounting | 24 | inclusive days, weekends, reserve/release/deduct, carry-forward, reset, boundary split, adjustments |
| test_workflow | 26 | both routes, department HOD, sequence, unauthorised/duplicate decisions, rejection at every stage, validation |
| test_effective_dates | 28 | stage-specific reassignment (wrong role, wrong department, expired/future holders, filtered dropdown); TA assignment & substitute periods (future, expired, crossing end date); HOD/DOAA/Director future/current/expired; scheduled handovers |
| test_auth_security | 22 | login, invalid password, inactive accounts, lockout, role pages, scoping, CSRF, uploads, audit log |
| test_ta | 16 | TA-only enforcement (incl. crafted POST), automatic assignment, substitute eligibility |
| test_views | 18 | every category through the form, tracking, PDF, withdraw, approver queues |
| test_admin | 20 | users, activation, supervisors, HOD, semesters, TA assignments, routes, reports, seed idempotency |
| test_browser | 5 | full apply→Director approval in Chromium, rejection reason, TA substitute list, non-TA, mobile nav |

In addition, both full approval routes were re-run by hand in a browser against a copy of the bundled demo database:
LV-2026-00014 (regular, crosses semesters) and LV-2026-00015 (TA Leave with substitute) each went
Supervisor/Faculty In-charge → HOD → DOAA → Director, with correct ledger deductions and notifications.

**Not tested:** real SMTP delivery, PostgreSQL (only SQLite was run), Safari/Firefox (Chromium only), load/concurrency
beyond row locking, screen-reader audit.

## 6. Policy assumptions needing institutional confirmation

No public LNMIIT PhD leave ordinance could be found, so every rule is configurable (Admin → Leave policies) and marked in the UI:

* Casual/Personal: 15 calendar days per semester, carry-forward Sem 1 → Sem 2 only, reset each academic year (as specified for this project).
* Semester dates are **demo dates**: contiguous accounting periods Jul–Dec and Jan–Jun so every day belongs to a semester.
* Medical: document required, back-dated start allowed; no entitlement/hospitalisation rule applied.
* ODL, LWP, Special Casual, TA Leave: no quota applied; none consume Casual Leave. LWP is not linked to payroll.
* Back-dated start dates are allowed only for Medical Leave. Withdrawal is allowed only while an application is in review (switchable in Settings); cancelling an already-approved leave is not implemented.
* A TA scholar's general leave goes to the Faculty In-charge of their **primary** TA assignment.
* Leave before a scholar's enrolment date earns no quota.

## 7. Research consulted

Ideas adopted (no portal was copied):

* IIT Guwahati PhD leave rules – Supervisor → TA Faculty → HOD chain; semester ordinary leave with carry-over → TA route and carry-forward model.
  <https://www.iitg.ac.in/biotech/documents/9cec9010fe460815ba3067d5799645e39521ad58.pdf>, <https://iitg.ac.in/biotech/Forms/PhD_Leave_Rules_Revised.pdf>
* IIT Delhi HSS / SIRe leave forms – TA supervisor sign-off; recommender sees days already availed → “Leave record” panel for approvers.
  <https://hss.iitd.ac.in/sites/default/files/pdf/Leave%20form%20for%20PG%20students.pdf>
* IIT Palakkad research-scholar form – alternate scholar for TA duties → substitute TA.
  <https://iitpkd.ac.in/sites/default/files/2025-02/Leave%20Application%20for%20Research%20Scholars.pdf>
* IIPE Visakhapatnam forms – address & phone during leave, recommend/sanction wording, DoAA for official tours.
  <https://iipe.ac.in/Academics/forms/pdf/PH22%20LEAVE%20AND%20TOUR%20APPLICATION.pdf>
* IISER Berhampur form – attachment checklist (medical certificate, travel details) → document rules per category.
* NIT Manipur / NIT Uttarakhand / IIEST Shibpur rules – weekends counted, annual reset, per-stretch limits → inclusive counting and `max_days_per_application`.
* BITS Pilani “Invigilation Leave Portal” (GitHub) – HOD sees only own department → department scoping.
* Zoho People leave help – available/used/pending balance and before/after preview while applying → balance cards and live summary.

## 8. Changes in this revision (independent review)

1. `reassign_current_step()` enforces stage-specific eligibility in the service layer; admin dropdown filtered per stage.
2. TA Leave requires a TA assignment valid for the whole leave period; substitutes need a same-course assignment
   valid for the whole period.
3. HOD, DOAA and Director resolution (and HOD/office visibility) check start/end dates as well as `is_active`;
   holders whose term has ended cannot decide pending applications.
4. The three "one active row" database constraints were replaced by date-overlap validation so future handovers and
   successive TA assignments can be recorded (migrations `accounts 0002`, `ta 0002`; existing data is untouched).
5. Related fixes: deactivating a future-dated record no longer sets an end date before its start; the admin overview
   warns about terms ending within 30 days with no successor and about applications held by someone whose term
   ended; status badges show Current / Scheduled / Ended / Inactive; the apply form shows TA assignment periods and
   warns when dates fall outside them.

## 9. Known limitations
Single-role accounts (a person who is both supervisor and HOD acts from one approver workspace, which works because
queues are assignment-based); no SSO or self-service password reset; no holiday calendar (all calendar days count by
design); email notifications are plain text.
