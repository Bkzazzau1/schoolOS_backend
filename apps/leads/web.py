"""The website's "Request a demo" form (skulgen.com/#contact) posts here: POST /demo-request/ on the API's own address.

skulgen.com is a static site, so this is the one piece of it that runs code. It is a plain HTML form - it works without script -
so it cannot carry a CSRF token, and does not need one: it only ever adds a lead, for SkulGen's staff to call.

  - A hidden "website" field that people never see and never fill in: anything in it is a robot, which is thanked and ignored.
  - Each internet address may send settings.DEMO_REQUESTS_PER_HOUR requests an hour (behind nginx, X-Real-IP is the sender's).
  - Without script: a request that is fine goes on to skulgen.com/thanks/; one with a problem gets a short page saying what to fix.
  - With script (the form adds js=1): the answer is JSON, {"ok": true} or {"ok": false, "message": "..."}, readable by the
    website's own pages only.
"""

import hashlib

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import services

HONEYPOT = "website"
_WINDOW = 3600


def _sender(request) -> str:
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "unknown"


def _over_limit(request) -> bool:
    key = "leads:demo:" + hashlib.sha256(_sender(request).encode()).hexdigest()[:32]
    cache.add(key, 0, _WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, _WINDOW)
        count = 1
    return count > settings.DEMO_REQUESTS_PER_HOUR


def _site() -> str:
    return settings.MARKETING_SITE_URLS[0] if settings.MARKETING_SITE_URLS else "https://skulgen.com"


def _for_site(request, response):
    origin = request.headers.get("Origin", "")
    if origin in settings.MARKETING_SITE_URLS:
        response["Access-Control-Allow-Origin"] = origin
    response["Vary"] = "Origin"
    return response


def _answer(request, *, problem: str = "", status: int = 200):
    if request.POST.get("js") == "1":
        body = {"ok": False, "message": problem} if problem else {"ok": True}
        return _for_site(request, JsonResponse(body, status=status if problem else 200))
    if problem:
        return render(request, "leads/demo_problem.html", {"message": problem, "back": f"{_site()}/#contact"}, status=status)
    return HttpResponseRedirect(f"{_site()}/thanks/", status=303)


@csrf_exempt
@never_cache
@require_POST
def demo_request(request):
    if request.POST.get(HONEYPOT):
        return _answer(request)
    if _over_limit(request):
        return _answer(
            request,
            problem="We have had several requests from your connection in the last hour. Please try again later, or email us at "
            "hello@skulgen.com.",
            status=429,
        )
    try:
        services.from_website(request.POST)
    except services.LeadProblem as problem:
        return _answer(request, problem=problem.message, status=400)
    return _answer(request)
