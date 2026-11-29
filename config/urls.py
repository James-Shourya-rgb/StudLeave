from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("", include("leaves.urls")),
    path("notifications/", include("notifications.urls")),
    path("manage/", include("adminpanel.urls")),
]

handler403 = "core.views.permission_denied"
handler404 = "core.views.page_not_found"
