"""Printed documents from the server.

- GET  schools/<id>/designs/report-cards/<card id>/pdf/
  The report card as a PDF, for anyone who may see that card (the report cards feature decides). A released card is
  issued (issuing.issue): the same file every time until the card, the design or the school's look changes, with
  the QR code that checks it. A card not released yet is drawn as it is now, with its "NOT YET RELEASED" notice,
  and nothing is kept.
- POST schools/<id>/designs/preview/   {"design": {...a design document...}}
  A preview of that design with a sample pupil (a long name, twenty subjects, long comments) and the school's own
  look. The owner, the administrator and the principal. An exam sheet's design is drawn the same way, with a sample
  pupil and booklet number 000123.
- GET  schools/<id>/designs/sheets/<product>/pdf/?kind=blank|named|extra
  Exam sheets (sheets.py): answer_booklet, answer_sheet, objective_sheet or graph_sheet. blank takes an optional
  section (the design of that section) and subject; named takes termId and classId (the class's roster that term),
  and optional subject and copies (1 to 3 each); extra is the answer sheet's extra sheet. The owner, the
  administrator and the principal (the principal for secondary classes, as for report cards). Named answer booklets
  carry new booklet numbers, given in the X-Booklet-Numbers header as "first-last".
- POST schools/<id>/designs/id-cards/check/   {"registrationIds": [...]} or {"studentIds": [...]}
  What printing these pupils' ID cards would do now: how many cards are the pupils' current ones already, how many
  change (their older cards stop being valid) and how many are new, and how many have no photograph.
- POST schools/<id>/designs/id-cards/pdf/     the same, with "layout": "sheet" or "single", and "replace": true to
  replace lost cards
  The pupils' ID cards (id_cards.py), each with its own QR code, at most id_cards.MAX_CARDS at once. The headers
  X-Cards, X-Cards-Issued, X-Cards-Replaced and X-Cards-Without-Photo say what happened. Needs the paid-plan feature
  "student_id_cards" once SkulGen's locks are on.
  Both: the owner and the administrator (with SkulGen Print).

All answer 503 when this server cannot make PDFs.
"""

import re

from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected
from apps.core.permissions import require_membership
from apps.media.storage.base import MediaStorageError

from . import (
    format as design_format, id_cards, issuing, look as school_look, pdf, report_card_html, sample, sheets, sources,
)
from .access import require_print
from .constants import DESIGN_EDITORS, DESIGN_READERS
from .handlers import sees_design

_UNSAFE = re.compile(r"[^A-Za-z0-9 ._-]+")


def _cannot_make():
    return Response(
        {"code": "pdf_unavailable", "message": "PDFs cannot be made on this server just now."},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _pdf(data: bytes, name: str) -> HttpResponse:
    response = HttpResponse(data, content_type="application/pdf")
    safe = " ".join(_UNSAFE.sub(" ", name).split())[:120] or "document"
    response["Content-Disposition"] = f'inline; filename="{safe}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


class ReportCardPdfView(APIView):
    def get(self, request, school_id, card_id):
        # Report cards stay readable whatever the school's subscription (academic continuity).
        membership = require_membership(
            request.user, school_id, membership_id=request.query_params.get("membership"), allow_when_restricted=True
        )
        card = sources.report_card(membership, card_id)
        if card is None:
            return Response({"code": "not_found", "message": "There is no such report card here."}, status=404)
        if not pdf.available():
            return _cannot_make()
        name = f"Report Card - {card.student_name} - {card.term}"
        try:
            data = issuing.issue(membership, card)[1] if card.released else issuing.preview(membership, card)
        except MediaStorageError:
            return Response(
                {"code": "storage_error", "message": "The report card could not be read just now. Try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return _pdf(data, name)


class DesignPreviewView(APIView):
    def post(self, request, school_id):
        membership = require_print(request, school_id, DESIGN_READERS)
        try:
            design = design_format.normalize(request.data.get("design"))
        except Rejected as rejected:
            return Response({"code": "rejected", "message": rejected.message}, status=422)
        if not pdf.available():
            return _cannot_make()
        if design["product"] == id_cards.KIND:
            return _pdf(id_cards.preview(membership.school, design), "Design preview")
        if design["product"] != "report_card":
            return _pdf(sheets.preview(membership.school, design), "Design preview")
        look = school_look.school_look(membership.school, design)
        html = report_card_html.build(design, look, sample.report_card(), sample=True)
        return _pdf(pdf.html_to_pdf(html), "Design preview")


class SheetPdfView(APIView):
    def get(self, request, school_id, product):
        membership = require_print(request, school_id, DESIGN_READERS)
        query = request.query_params
        section = (query.get("section") or "").strip()[:128]
        if section and not sees_design(membership, section):
            return Response({"code": "not_found", "message": "There is no such section here."}, status=404)
        try:
            made = sheets.make(
                membership, product, kind=query.get("kind") or "blank", term_id=query.get("termId") or "",
                class_id=query.get("classId") or "", section=section, subject=query.get("subject") or "",
                copies=query.get("copies"),
            )
        except Rejected as rejected:
            return Response({"code": "rejected", "message": rejected.message}, status=422)
        except pdf.RendererUnavailable:
            return _cannot_make()
        response = _pdf(made.data, made.name)
        response["X-Sheet-Pages"] = str(made.pages)
        if made.first_serial:
            response["X-Booklet-Numbers"] = f"{made.first_serial}-{made.last_serial}"
        return response


def _id_list(value, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and 0 < len(item) <= 128 for item in value):
        raise Rejected(f"{label} must be a list of ids.")
    return value


def _id_card_pupils(membership, body) -> list:
    if not isinstance(body, dict):
        raise Rejected("Send the pupils to print ID cards for.")
    return id_cards.pupils_for(
        membership, registration_ids=_id_list(body.get("registrationIds"), "registrationIds"),
        student_ids=_id_list(body.get("studentIds"), "studentIds"),
    )


class IdCardCheckView(APIView):
    def post(self, request, school_id):
        membership = require_print(request, school_id, DESIGN_EDITORS)
        try:
            return Response(id_cards.check(membership, _id_card_pupils(membership, request.data)))
        except Rejected as rejected:
            return Response({"code": "rejected", "message": rejected.message}, status=422)


class IdCardPdfView(APIView):
    def post(self, request, school_id):
        from apps.billing.premium_access import STUDENT_ID_CARDS, enforce_premium

        membership = require_print(request, school_id, DESIGN_EDITORS)
        enforce_premium(membership.school, code=STUDENT_ID_CARDS)
        body = request.data if isinstance(request.data, dict) else {}
        replace = body.get("replace", False)
        if not isinstance(replace, bool):
            return Response({"code": "rejected", "message": "replace must be true or false."}, status=422)
        try:
            pupils = _id_card_pupils(membership, request.data)
            made = id_cards.make(membership, pupils, layout=body.get("layout") or "sheet", replace=replace)
        except Rejected as rejected:
            return Response({"code": "rejected", "message": rejected.message}, status=422)
        except pdf.RendererUnavailable:
            return _cannot_make()
        name = f"ID card - {pupils[0].name}" if len(pupils) == 1 else "Student ID cards"
        response = _pdf(made.data, name)
        response["X-Cards"] = str(made.cards)
        response["X-Cards-Issued"] = str(made.issued)
        response["X-Cards-Replaced"] = str(made.replaced)
        response["X-Cards-Without-Photo"] = str(made.without_photo)
        return response
