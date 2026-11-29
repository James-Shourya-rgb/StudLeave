from django.urls import path

from . import views

app_name = "adminpanel"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("users/", views.users, name="users"),
    path("users/scholars/", views.users, {"audience": "scholars"}, name="scholars"),
    path("users/faculty/", views.users, {"audience": "faculty"}, name="faculty"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/<int:pk>/", views.user_edit, name="user_edit"),
    path("users/<int:pk>/toggle/", views.user_toggle, name="user_toggle"),
    path("users/<int:pk>/password/", views.user_password, name="user_password"),
    path("supervisors/", views.supervisors, name="supervisors"),
    path("workflow/", views.routes, name="routes"),
    path("applications/", views.applications, name="applications"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("balances/", views.balances, name="balances"),
    path("balances/<int:user_id>/", views.balance_detail, name="balance_detail"),
    path("reports/", views.report_index, name="reports"),
    path("reports/<slug:key>/", views.report_view, name="report"),
    path("settings/", views.settings_view, name="settings"),
    path("audit/", views.audit_log, name="audit"),
    path("s/<slug:key>/", views.crud_list, name="crud_list"),
    path("s/<slug:key>/new/", views.crud_form, name="crud_create"),
    path("s/<slug:key>/<int:pk>/", views.crud_form, name="crud_edit"),
    path("s/<slug:key>/<int:pk>/toggle/", views.crud_toggle, name="crud_toggle"),
]
