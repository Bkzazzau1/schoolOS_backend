from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import CHANNELS
from .services import download_url, latest


class LatestReleaseView(APIView):
    """GET app/release/?channel=apk  (no sign-in)

    The newest build released on a channel, and where to get it. The app asks when it
    starts; an older build never gets this far, because it is answered with 426
    update_required first (apps.releases.middleware).
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        channel = request.query_params.get("channel", "").strip().lower()
        if channel not in CHANNELS:
            return Response({"code": "unknown_channel", "message": "Unknown channel."}, status=400)
        newest = latest(channel)
        return Response(
            {
                "channel": channel,
                "latestBuild": newest.build if newest else None,
                "version": newest.version if newest else "",
                "downloadUrl": download_url(channel),
            }
        )
