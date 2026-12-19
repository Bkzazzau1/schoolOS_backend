from django.urls import path

from apps.accounts.message_preferences import MessagePreferencesView

from .views import MeView

urlpatterns = [
    path("me/", MeView.as_view()),
    path("me/messages/", MessagePreferencesView.as_view()),
]
