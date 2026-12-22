from django.urls import path

from .api import SchoolRewardsView

urlpatterns = [
    path("schools/<uuid:school_id>/rewards/", SchoolRewardsView.as_view()),
]
