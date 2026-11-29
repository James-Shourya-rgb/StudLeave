from django.urls import path

from . import views

app_name = "leaves"

urlpatterns = [
    path("scholar/", views.scholar_dashboard, name="scholar_dashboard"),
    path("scholar/apply/", views.apply, name="apply"),
    path("scholar/apply/preview/", views.balance_preview, name="balance_preview"),
    path("scholar/applications/", views.my_applications, name="my_applications"),
    path("scholar/balance/", views.my_balance, name="balance"),
    path("review/", views.review_dashboard, name="review"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("applications/<int:pk>/decide/", views.decide_view, name="decide"),
    path("applications/<int:pk>/withdraw/", views.withdraw_view, name="withdraw"),
    path("applications/<int:pk>/pdf/", views.application_pdf, name="application_pdf"),
    path("applications/<int:pk>/documents/<int:doc_id>/", views.document_download, name="document_download"),
]
