from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/designs/"

urlpatterns = [
    path(f"{_BASE}templates/", views.TemplatesView.as_view()),
    path(f"{_BASE}<str:design_id>/check/", views.CheckView.as_view()),
    path(f"{_BASE}<str:design_id>/publish/", views.PublishView.as_view()),
    path(f"{_BASE}<str:design_id>/versions/", views.VersionsView.as_view()),
    path(f"{_BASE}<str:design_id>/versions/<int:number>/", views.VersionView.as_view()),
]
