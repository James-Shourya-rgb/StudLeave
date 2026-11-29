"""Built-in workflow routes and leave categories (shared by the data migration and seed_demo --fresh)."""
ROUTES = [
    ("REGULAR", "Regular PhD route", "Scholar → Thesis Supervisor → HOD → DOAA → Director",
     ["SUPERVISOR", "HOD", "DOAA", "DIRECTOR"]),
    ("TA", "TA scholar route", "Scholar → Faculty In-charge → HOD → DOAA → Director",
     ["FACULTY_INCHARGE", "HOD", "DOAA", "DIRECTOR"]),
]

DEMO = "Demo policy specified for this project; confirm with the institute before real use."
UNVERIFIED = "No quota is applied because an official entitlement has not been confirmed."

CATEGORIES = [
    dict(code="CASUAL", name="Casual / Personal Leave", short_name="Casual", sort_order=10, color="#2f5bd3",
         description="Short personal leave. Counted in calendar days, weekends included.",
         policy_note="15 calendar days per semester; unused Semester 1 days carry into Semester 2 of the same "
                     "academic year; balance resets at the start of each academic year. " + DEMO,
         quota_per_semester=15, carry_forward_within_year=True),
    dict(code="MEDICAL", name="Medical Leave", short_name="Medical", sort_order=20, color="#c2410c",
         description="Leave on medical grounds. Attach a medical certificate or other supporting document.",
         policy_note="Supporting document required (configurable). No medical entitlement or hospitalisation rule "
                     "is applied. " + UNVERIFIED,
         requires_document=True, document_label="Medical certificate", allow_backdated=True),
    dict(code="ODL", name="On-Duty Leave (ODL)", short_name="ODL", sort_order=30, color="#0f766e",
         description="Official representation of the institute: conferences, workshops, academic events.",
         policy_note="Does not consume Casual Leave. " + UNVERIFIED,
         requires_event_details=True, document_label="Invitation / acceptance letter"),
    dict(code="LWP", name="Leave Without Pay (LWP)", short_name="LWP", sort_order=40, color="#6b21a8",
         description="Leave without stipend. Recorded separately from Casual Leave.",
         policy_note="Payroll deductions are not integrated with this portal. " + UNVERIFIED),
    dict(code="SPECIAL_CASUAL", name="Special Casual Leave", short_name="Special CL", sort_order=50,
         color="#a16207", description="Special casual leave for situations recognised by the institute.",
         policy_note=UNVERIFIED + " The administrator can set a quota once the rule is confirmed."),
    dict(code="TA_LEAVE", name="TA Leave", short_name="TA Leave", sort_order=60, color="#be185d",
         description="Leave from teaching-assistant duties. Only for scholars registered as TAs; your course, "
                     "Faculty In-charge and eligible substitutes are filled in automatically.",
         policy_note="Available only to TA scholars (checked on the server). Does not consume Casual Leave. "
                     "Uses the TA approval route. " + UNVERIFIED,
         ta_only=True, route_override="TA"),
]



def ensure_defaults(apps=None):
    """Create any missing built-in routes, categories and the settings row. Never overwrites edits."""
    if apps is None:
        from django.apps import apps as global_apps
        apps = global_apps
    WorkflowRoute = apps.get_model("leaves", "WorkflowRoute")
    WorkflowStage = apps.get_model("leaves", "WorkflowStage")
    LeaveCategory = apps.get_model("leaves", "LeaveCategory")
    PortalSettings = apps.get_model("core", "PortalSettings")
    for code, name, desc, stages in ROUTES:
        route, created = WorkflowRoute.objects.get_or_create(code=code, defaults={"name": name, "description": desc})
        if created:
            for i, st in enumerate(stages, start=1):
                WorkflowStage.objects.create(route=route, order=i, stage=st)
    for data in CATEGORIES:
        values = {k: v for k, v in data.items() if k != "code"}
        LeaveCategory.objects.get_or_create(code=data["code"], defaults={**values, "is_system": True})
    PortalSettings.objects.get_or_create(pk=1)
