from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import membership_from_request

from . import audience, emails, services
from .models import Campaign, CampaignStatus


def _json(campaign: Campaign) -> dict:
    return {
        "id": str(campaign.id),
        "title": campaign.title,
        "body": campaign.body,
        "startsAt": campaign.effective_from.isoformat(),
        "pictureUrl": emails.picture_url(campaign),
        "buttonLabel": campaign.button_label,
        "buttonUrl": campaign.button_url,
    }


class ActiveAnnouncementsView(APIView):
    """GET schools/<school>/announcements/active/

    The campaign pop-ups showing right now for this person, in this role at this
    school, oldest first. Read-only: only SkulGen's console writes campaigns.
    (Called "announcements" because that is what the app asked for before
    campaigns could do more than a pop-up; the answer is the same shape.)
    """

    def get(self, request, school_id):
        me = membership_from_request(request, school_id, allow_when_restricted=True)
        return Response({"announcements": [_json(c) for c in audience.live_popups_for(me)]})


class _PopupEventView(APIView):
    record = None

    def post(self, request, school_id, campaign_id):
        me = membership_from_request(request, school_id, allow_when_restricted=True)
        campaign = get_object_or_404(Campaign.objects.exclude(status=CampaignStatus.DRAFT), id=campaign_id, by_popup=True)
        if not audience.is_for(campaign, me):
            raise Http404
        type(self).record(campaign, me)
        return Response(status=204)


class PopupSeenView(_PopupEventView):
    """POST schools/<school>/announcements/<campaign>/seen/ - the pop-up was shown."""

    record = staticmethod(services.record_seen)


class PopupClickedView(_PopupEventView):
    """POST schools/<school>/announcements/<campaign>/clicked/ - its button was pressed."""

    record = staticmethod(services.record_clicked)


class CampaignPictureView(APIView):
    """GET campaigns/<campaign>/picture/ - the campaign's picture, for the app and
    for email. Open to anyone with the address, like any picture in an email."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request, campaign_id):
        campaign = Campaign.objects.filter(id=campaign_id).only("picture", "picture_type").first()
        if campaign is None or not campaign.picture_type or not campaign.picture:
            raise Http404
        response = HttpResponse(bytes(campaign.picture), content_type=campaign.picture_type)
        response["Cache-Control"] = "public, max-age=86400"
        response["X-Content-Type-Options"] = "nosniff"
        return response
