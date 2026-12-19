from django.urls import path

from .views import LatestReleaseView

urlpatterns = [
    path("app/release/", LatestReleaseView.as_view()),
]
