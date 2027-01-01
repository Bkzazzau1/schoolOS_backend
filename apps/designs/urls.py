from django.urls import path

from . import document_views, views

_BASE = "schools/<uuid:school_id>/designs/"

urlpatterns = [
    path(f"{_BASE}templates/", views.TemplatesView.as_view()),
    path(f"{_BASE}preview/", document_views.DesignPreviewView.as_view()),
    path(f"{_BASE}report-cards/<str:card_id>/pdf/", document_views.ReportCardPdfView.as_view()),
    path(f"{_BASE}sheets/<str:product>/pdf/", document_views.SheetPdfView.as_view()),
    path(f"{_BASE}id-cards/check/", document_views.IdCardCheckView.as_view()),
    path(f"{_BASE}id-cards/pdf/", document_views.IdCardPdfView.as_view()),
    path(f"{_BASE}<str:design_id>/check/", views.CheckView.as_view()),
    path(f"{_BASE}<str:design_id>/publish/", views.PublishView.as_view()),
    path(f"{_BASE}<str:design_id>/versions/", views.VersionsView.as_view()),
    path(f"{_BASE}<str:design_id>/versions/<int:number>/", views.VersionView.as_view()),
]
