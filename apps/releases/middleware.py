"""Refuses an app build that is older than the newest release on its channel.

The app says where it came from and which build it is on every call
(X-SkulGen-Channel, X-SkulGen-Build). If a newer build has been released there, the
answer is 426 with code "update_required", and the app shows "Update SkulGen" and
nothing else. Calls without those headers (builds from before this existed, other
callers) are not affected: there is no telling which build they are.
"""

from django.http import JsonResponse

from .models import CHANNELS
from .services import download_url, newer_build

MESSAGE = "A new version of SkulGen is out. Update the app to keep using it."


class UpdateRequiredMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/api/") and request.method != "OPTIONS":
            channel = request.headers.get("X-SkulGen-Channel", "").strip().lower()
            build = request.headers.get("X-SkulGen-Build", "").strip()
            if channel in CHANNELS and build.isdigit():
                newest = newer_build(channel, int(build))
                if newest is not None:
                    return JsonResponse(
                        {
                            "code": "update_required",
                            "message": MESSAGE,
                            "latestBuild": newest,
                            "yourBuild": int(build),
                            "channel": channel,
                            "downloadUrl": download_url(channel),
                        },
                        status=426,
                    )
        return self.get_response(request)
