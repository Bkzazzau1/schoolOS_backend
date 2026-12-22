from django.urls import path

from .views import EnrolView, PeopleView, RemoveView, TemplatesView

urlpatterns = [
    path("schools/<uuid:school_id>/fingerprints/templates/", TemplatesView.as_view()),
    path("schools/<uuid:school_id>/fingerprints/people/", PeopleView.as_view()),
    path("schools/<uuid:school_id>/fingerprints/enrol/", EnrolView.as_view()),
    path("schools/<uuid:school_id>/fingerprints/remove/", RemoveView.as_view()),
]
