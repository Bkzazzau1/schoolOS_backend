"""The page a printed document's QR code opens: GET /verify/<token>/ on the API's own address. Anyone may open it.

For a report card it says only whether the copy is the school's current one (valid, replaced by a newer copy, or
cancelled), which school, which session and term, and the pupil's initials. Never a score, a full name, a photograph,
a contact or an id: these are children's records.

A student ID card is checked by whoever the card is shown to (a gate, an exam hall), so, as the school's owner chose,
it also says the pupil's full name, with the date the card expires: valid, expired, replaced by a newer card,
cancelled (reported lost), or not valid yet (a plastic card not delivered yet). Never the photograph, the class, a
number or a contact.

Every unknown or malformed token gets the same answer. Each internet address may check
settings.DOCUMENT_CHECKS_PER_HOUR documents an hour, the page is never cached or indexed.
"""

import hashlib
import re
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.template import Context, Engine
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .id_cards import KIND as ID_CARD, long_date as long_day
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


_CARD_SAYS = {
    IssuedDocument.Status.VALID: ("valid", "This is a genuine student ID card", "It is the pupil's current card."),
    "expired": ("expired", "This student ID card has expired", "Ask the school for a new card."),
    IssuedDocument.Status.REPLACED: (
        "replaced", "This ID card has been replaced",
        "The school has given this pupil a newer card, so this one is no longer valid.",
    ),
    IssuedDocument.Status.CANCELLED: (
        "cancelled", "This ID card was cancelled",
        "The school has cancelled it, for example because it was reported lost. Ask the school about it.",
    ),
    IssuedDocument.Status.PENDING: (
        "pending", "This ID card is not valid yet",
        "The school has ordered it, and it becomes valid once the school receives it.",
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
    if document.kind == ID_CARD:
        return _id_card(document)
    state, heading, text = _SAYS.get(document.status, _SAYS[IssuedDocument.Status.CANCELLED])
    return _page({
        "state": state, "heading": heading, "text": text,
        "school": document.school.name, "session": document.session, "term": document.term,
        "initials": document.initials, "issued": long_date(document.issued_at),
    }, 200)


def _id_card(document) -> HttpResponse:
    expires = str((document.data or {}).get("expiresOn") or "")
    status = document.status
    if status == IssuedDocument.Status.VALID and (not expires or expires < timezone.localdate().isoformat()):
        status = "expired"
    state, heading, text = _CARD_SAYS[status]
    return _page({
        "state": state, "heading": heading, "text": text, "card": True,
        "school": document.school.name, "pupil": (document.data or {}).get("name", ""),
        "expires": long_day(expires) if expires else "", "issued": long_date(document.issued_at),
    }, 200)
