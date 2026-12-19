from django.urls import path

from .views import OrganizationListCreateView, OrganizationSchoolPlaceView, OrganizationSchoolsView

urlpatterns = [
    path("organizations/", OrganizationListCreateView.as_view()),
    path(
        "organizations/<uuid:organization_id>/schools/",
        OrganizationSchoolsView.as_view(),
    ),
    path(
        "organizations/<uuid:organization_id>/schools/<uuid:school_id>/place/",
        OrganizationSchoolPlaceView.as_view(),
    ),
]
