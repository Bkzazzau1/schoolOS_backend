from django.urls import path

from .views import ActiveAnnouncementsView, CampaignPictureView, PopupClickedView, PopupSeenView

urlpatterns = [
    path("schools/<uuid:school_id>/announcements/active/", ActiveAnnouncementsView.as_view()),
    path("schools/<uuid:school_id>/announcements/<uuid:campaign_id>/seen/", PopupSeenView.as_view()),
    path("schools/<uuid:school_id>/announcements/<uuid:campaign_id>/clicked/", PopupClickedView.as_view()),
    path("campaigns/<uuid:campaign_id>/picture/", CampaignPictureView.as_view()),
]
