# StudLeave – PhD Scholar Leave Management Portal

StudLeave is a Django-based leave management portal developed for PhD scholars at LNMIIT. It streamlines leave applications, multi-level approvals, leave-balance tracking, Teaching Assistant (TA) coverage, and administrative management through dedicated role-based dashboards.

## Features

- **Role-Based Authentication:** Dedicated access for PhD Scholars, Thesis Supervisors, Faculty In-charges, HODs, DOAA, Director, and Administrators.
- **Leave Applications:** Scholars can submit leave requests, track application status, view leave history, and download application PDFs.
- **Multi-Level Approval Workflow:** Sequential approval and rejection process with role-based authorization and decision tracking.
- **Leave Balance Management:** Tracks semester quotas, carry-forward balances, pending leave reservations, and deductions after final approval.
- **TA Management:** Supports TA assignments, substitute selection, and course-specific validation.
- **Admin Dashboard:** Manage users, assignments, applications, approval workflows, and leave balances.
- **Reports:** Generate administrative reports and export data in CSV and PDF formats.
- **Notifications:** In-app notifications for application updates and approval decisions.
- **Audit Trail:** Maintains records of important user and administrative actions.
- **Automated Testing:** Includes unit, integration, and browser-based tests using Playwright.

## Screenshots

### Login and Scholar Dashboard

![Login Page](docs/screenshots/01-login.png)

![Scholar Dashboard](docs/screenshots/02-scholar-dashboard.png)

### Leave Management

![Apply for Leave](docs/screenshots/03-apply-for-leave.png)

![Application History](docs/screenshots/04-scholar-application-history.png)

![Leave Balance](docs/screenshots/05-scholar-leave-balance.png)

### Approval Dashboards

**Thesis Supervisor**

![Supervisor Dashboard](docs/screenshots/06-supervisor-review-dashboard.png)

**Faculty In-charge**

![Faculty In-charge Dashboard](docs/screenshots/06-faculty_incharge-review-dashboard.png)

**HOD**

![HOD Dashboard](docs/screenshots/06-hod-review-dashboard.png)

**DOAA**

![DOAA Dashboard](docs/screenshots/06-doaa-review-dashboard.png)

**Director**

![Director Dashboard](docs/screenshots/06-director-review-dashboard.png)

### Administration

![Admin Overview](docs/screenshots/07-admin-overview.png)

![User Management](docs/screenshots/08-admin-users.png)

![Application Management](docs/screenshots/09-admin-applications.png)

![Leave Balances](docs/screenshots/10-admin-balances.png)

![Reports](docs/screenshots/11-admin-reports.png)

![Audit Log](docs/screenshots/12-admin-audit-log.png)

> The screenshot paths above refer to images generated using the Playwright screenshot script. The PNG files must be present in `docs/screenshots/` for the images to render on GitHub.

## Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python |
| Backend | Django |
| Database | SQLite, Django ORM |
| Frontend | HTML, CSS, JavaScript, Django Templates |
| PDF Generation | ReportLab |
| Testing | Django Test Framework, Playwright |
| Version Control | Git, GitHub |

## Project Structure

```text
StudLeave/
├── accounts/          # Authentication and user profiles
├── adminpanel/        # Administration dashboard and reports
├── audit/             # Audit trail
├── config/            # Django project configuration
├── core/              # Shared utilities and permissions
├── leaves/            # Leave applications and workflows
├── notifications/     # Notification functionality
├── ta/                # Teaching Assistant management
├── templates/         # HTML templates
├── static/            # CSS, JavaScript and static assets
├── tests/             # Automated tests
├── docs/
│   └── screenshots/   # Application screenshots
├── manage.py
├── requirements.txt
└── README.md
```

## Installation and Setup

### Prerequisites

- Python 3.12 or later
- pip

### 1. Clone the Repository

```bash
git clone https://github.com/James-Shourya-rgb/StudLeave.git
cd StudLeave
```

### 2. Create a Virtual Environment

**Windows:**

```bash
python -m venv venv
venv\Scripts\activate
```

**Linux/macOS:**

```bash
python -m venv venv
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Apply Database Migrations

```bash
python manage.py migrate
```

### 5. Populate Demo Data

```bash
python manage.py seed_demo
```

### 6. Start the Development Server

```bash
python manage.py runserver
```

Open the application at:

`http://127.0.0.1:8000/`

## Automated Testing

Run the Django test suite:

```bash
python manage.py test -v 2
```

For browser-based tests, install Playwright and Chromium:

```bash
pip install playwright
python -m playwright install chromium
```

The recorded test run completed with:

- **159 tests run**
- **159 passed**
- **0 failed**
- **0 skipped**

The test suite covers authentication, role-based permissions, leave accounting, approval workflows, TA assignments, administrative functionality, and browser interactions.

## Approval Workflows

The portal supports two main approval routes.

### Regular Leave

```text
PhD Scholar
     |
     v
Thesis Supervisor
     |
     v
HOD
     |
     v
DOAA
     |
     v
Director
```

### TA-Related Leave

```text
PhD Scholar
     |
     v
Faculty In-charge
     |
     v
HOD
     |
     v
DOAA
     |
     v
Director
```

Approvals are processed sequentially, and only the currently assigned approver can take action at each stage.

## Leave Management

The leave accounting system maintains a ledger of leave transactions and supports:

- Semester-wise leave quotas.
- Carry-forward and yearly reset rules.
- Reservation of leave days for pending applications.
- Release of reserved days for rejected or withdrawn applications.
- Leave deductions after final approval.
- Applications spanning multiple semesters.
- Manual leave-balance adjustments.

## TA Management

The TA module provides functionality for managing courses, scholar assignments, and Faculty In-charges.

It also supports substitute selection and validates that substitutes have suitable course assignments covering the requested leave period.

## Security and Reliability

- Django authentication and password hashing.
- Role-based access control.
- CSRF protection.
- Validation of uploaded documents.
- Permission-controlled document access.
- Login throttling and inactive-account handling.
- Audit logging of important actions.
- Automated tests for business logic and access permissions.

## Project Information

| Detail | Information |
|---|---|
| Project | StudLeave – PhD Scholar Leave Management Portal |
| Institution | LNMIIT |
| Project Type | Academic Team Project |
| Repository | [GitHub – StudLeave](https://github.com/James-Shourya-rgb/StudLeave) |

**Note:** Demo records are fictional. Leave quotas and institutional workflow settings are configurable project assumptions and should not be interpreted as official LNMIIT policy.