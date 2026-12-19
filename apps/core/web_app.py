"""Lets the SkulGen web app, served from its own address, call this API.

A browser will not let a page on app.skulgen.com read answers from
api.skulgen.com unless this server says, on each answer, that it may. Only
the addresses listed in WEB_APP_ORIGINS are told so, and only for the API:
the admin, the console and the union pages are never opened up this way.

The API identifies people by the token the app sends in the Authorization
header, never by a cookie, so allowing these addresses gives a page nothing
it was not already handed by the person signing in. Cookies are deliberately
not allowed across addresses.
"""

from django.conf import settings
from django.http import HttpResponse

_PATHS = ("/api/",)
# x-skulgen-*: which build of the app is calling (apps.releases.middleware).
_ALLOW_HEADERS = "authorization, content-type, accept, x-skulgen-channel, x-skulgen-build"
_ALLOW_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"


class WebAppAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.origins = frozenset(settings.WEB_APP_ORIGINS)

    def __call__(self, request):
        origin = request.headers.get("Origin", "")
        allowed = bool(self.origins) and origin in self.origins and request.path.startswith(_PATHS)
        if allowed and request.method == "OPTIONS" and "Access-Control-Request-Method" in request.headers:
            # The browser asking, before the real request, whether it may send it.
            response = HttpResponse(status=204)
            response["Access-Control-Allow-Methods"] = _ALLOW_METHODS
            response["Access-Control-Allow-Headers"] = _ALLOW_HEADERS
            response["Access-Control-Max-Age"] = "86400"
        else:
            response = self.get_response(request)
        if allowed:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Expose-Headers"] = "content-disposition, content-length"
            response["Vary"] = ", ".join(filter(None, [response.get("Vary"), "Origin"]))
        return response
