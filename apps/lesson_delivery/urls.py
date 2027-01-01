from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/lesson-plans/"

urlpatterns = [
    path(f"{_BASE}signing/", views.SigningView.as_view()),
    path(f"{_BASE}signing/weeks/", views.SignerWeeksView.as_view()),
    path(f"{_BASE}signing/pdf/", views.SignerPdfView.as_view()),
    path(f"{_BASE}signature/", views.SignatureView.as_view()),
    path(f"{_BASE}pdf/", views.TeacherPdfView.as_view()),
    path(f"{_BASE}<uuid:plan_id>/", views.PlanView.as_view()),
    path(f"{_BASE}<uuid:plan_id>/pdf/", views.PlanPdfView.as_view()),
    path(f"{_BASE}<uuid:plan_id>/<slug:action>/", views.PlanActionView.as_view()),
]
