from django.urls import path

from .views_join import InvitationResendView, InvitationsView, InvitationView, JoinOverviewView, SharedLinkView
from .views_owner import StaffInvitationView, UnlinkView, WelcomeEmailView
from .views_public import AcceptView, PreviewView

urlpatterns = [
    path("invitations/<str:token>/", PreviewView.as_view()),
    path("invitations/<str:token>/accept/", AcceptView.as_view()),
    path("owner/schools/<uuid:school_id>/staff/<str:staff_id>/invitation/", StaffInvitationView.as_view()),
    path("owner/schools/<uuid:school_id>/staff/<str:staff_id>/unlink/", UnlinkView.as_view()),
    path("owner/schools/<uuid:school_id>/staff/<str:staff_id>/welcome/", WelcomeEmailView.as_view()),
    # Staff registering themselves from a link (apps/invitations/join.py).
    path("owner/schools/<uuid:school_id>/staff-join/", JoinOverviewView.as_view()),
    path("owner/schools/<uuid:school_id>/staff-join/shared-link/", SharedLinkView.as_view()),
    path("owner/schools/<uuid:school_id>/staff-join/invitations/", InvitationsView.as_view()),
    path("owner/schools/<uuid:school_id>/staff-join/invitations/<str:link_id>/", InvitationView.as_view()),
    path("owner/schools/<uuid:school_id>/staff-join/invitations/<str:link_id>/resend/", InvitationResendView.as_view()),
]
