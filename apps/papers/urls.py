from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/papers/"

urlpatterns = [
    path(f"{_BASE}choices/", views.ChoicesView.as_view()),
    path(f"{_BASE}bank/", views.BankView.as_view()),
    path(f"{_BASE}bank/<uuid:question_id>/pictures/<uuid:asset_id>/", views.BankPictureView.as_view()),
    path(_BASE, views.PapersView.as_view()),
    path(f"{_BASE}<uuid:paper_id>/", views.PaperView.as_view()),
    path(f"{_BASE}<uuid:paper_id>/pdf/", views.PaperPdfView.as_view()),
    path(f"{_BASE}<uuid:paper_id>/answer-sheet/", views.PaperAnswerSheetView.as_view()),
    path(f"{_BASE}<uuid:paper_id>/<slug:action>/", views.PaperActionView.as_view()),
]
