from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/attendance/"

urlpatterns = [
    path(f"{_BASE}summary/", views.SummaryView.as_view()),
    path(f"{_BASE}register/", views.RegisterView.as_view()),
    path(f"{_BASE}times/", views.TimesView.as_view()),
]
