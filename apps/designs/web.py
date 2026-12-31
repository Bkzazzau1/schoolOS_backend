"""The page a printed document's QR code opens: GET /verify/<token>/ on the API's own address. Anyone may open it.

It says only whether the copy is the school's current one (valid, replaced by a newer copy, or cancelled), which
school, which session and term, and the pupil's initials. Never a score, a full name, a photograph, a contact or an
id: these are children's records. Every unknown or malformed token gets the same answer. Each internet address may
check settings.DOCUMENT_CHECKS_PER_HOUR documents an hour, the page is never cached or indexed.
"""

import hashlib
import re
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.template import Context, Engine
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import IssuedDocument
from .report_card_html import long_date

_ENGINE = Engine(dirs=[str(Path(__file__).resolve().parent / "html")], autoescape=True)
_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,64}")
_WINDOW = 3600

_SAYS = {
    IssuedDocument.Status.VALID: ("valid", "This is a genuine report card", "It is the school's current copy."),
    IssuedDocument.Status.REPLACED: (
        "replaced", "This report card has been replaced",
        "This copy is no longer current: the school is correcting the card or has issued a newer copy. "
        "Ask the school for the current one.",
    ),
    IssuedDocument.Status.CANCELLED: (
        "cancelled", "This report card was cancelled", "The school has withdrawn it. Ask the school about it.",
    ),
}


def _sender(request) -> str:
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "unknown"


def _over_limit(request) -> bool:
    key = "designs:verify:" + hashlib.sha256(_sender(request).encode()).hexdigest()[:32]
    cache.add(key, 0, _WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, _WINDOW)
        count = 1
    return count > settings.DOCUMENT_CHECKS_PER_HOUR


def _page(context: dict, status: int) -> HttpResponse:
    response = HttpResponse(_ENGINE.get_template("verify.html").render(Context(context)), status=status)
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "same-origin"  # the token never goes to another site (and see test_referrer_policy)
    return response


@never_cache
@require_GET
def verify(request, token):
    if _over_limit(request):
        return _page({"state": "busy", "heading": "Too many checks", "text": "Please try again in an hour."}, 429)
    document = (
        IssuedDocument.objects.select_related("school").filter(token=token).first() if _TOKEN.fullmatch(token) else None
    )
    if document is None:
        return _page({
            "state": "unknown", "heading": "This code is not one SkulGen issued",
            "text": "The document may not be genuine. Ask the school that issued it.",
        }, 404)
    state, heading, text = _SAYS[document.status]
    return _page({
        "state": state, "heading": heading, "text": text,
        "school": document.school.name, "session": document.session, "term": document.term,
        "initials": document.initials, "issued": long_date(document.issued_at),
    }, 200)
