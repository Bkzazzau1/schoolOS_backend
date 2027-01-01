"""The designs endpoints. Drafts and the brand kit travel as synced records; these are the parts that need the server.

- GET  schools/<id>/designs/templates/
  The templates a design starts from, each with the starting value of every setting. The owner, the administrator
  and the principal.
- GET  schools/<id>/designs/<design id>/check/
  What stops the draft from being published now: {"ready", "problems": [{"code", "message"}]}. The same people.
- POST schools/<id>/designs/<design id>/publish/
  The draft becomes the newest version and goes to every device. The owner only. A draft that is not ready is
  refused with code "design_not_ready" and its problems; publishing an unchanged draft again makes no new version.
- GET  schools/<id>/designs/<design id>/versions/
- GET  schools/<id>/designs/<design id>/versions/<number>/
  Every published version, newest first, and one version with its whole design. The owner, the administrator and
  the principal.

A design id is a product (the whole school) or "<product>:<section id>": report_card, or an exam sheet
(answer_booklet, answer_sheet, objective_sheet, graph_sheet). Someone the owner limited to one
campus is told another campus's section design does not exist.
"""

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected

from . import checks, format as design_format, id_card_format, id_card_html, id_cards, services, sheet_format, templates
from .access import require_print
from .constants import DESIGN_READERS, PUBLISHERS
from .handlers import parse_design_id, sees_design
from .models import SchoolDesignVersion


def _membership(request, school_id, roles):
    return require_print(request, school_id, roles)


def _not_found():
    return Response({"code": "not_found", "message": "There is no such design here."}, status=status.HTTP_404_NOT_FOUND)


def _design(membership, design_id):
    """The design's section, or None if this membership may not know of the design (the caller answers 404)."""
    try:
        _product, section = parse_design_id(design_id)
    except Rejected:
        return None, False
    return section, sees_design(membership, section)


def _rejected(rejected: Rejected) -> Response:
    return Response({"code": "rejected", "message": rejected.message}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)


def version_json(version: SchoolDesignVersion, *, with_design: bool = False) -> dict:
    body = services.published_payload(version)
    if not with_design:
        body.pop("design")
    return body


class TemplatesView(APIView):
    def get(self, request, school_id):
        _membership(request, school_id, DESIGN_READERS)
        return Response({
            "format": design_format.FORMAT,
            "products": list(design_format.PRODUCTS),
            "templates": [
                {
                    "key": template.key,
                    "product": template.product,
                    "title": template.title,
                    "description": template.description,
                    "headerLogoMm": template.header_logo_mm,
                    "defaults": dict(template.defaults),
                }
                for template in templates.TEMPLATES.values()
            ],
            "limits": {
                "watermarkLogoMm": templates.WATERMARK_LOGO_MM,
                "minLogoDpi": checks.MIN_LOGO_DPI,
                "minWatermarkDpi": checks.MIN_WATERMARK_DPI,
                "maxSignatures": design_format.MAX_SIGNATURES,
                "maxSubjectsFirst": design_format.MAX_SUBJECTS_FIRST,
                "sheets": {
                    "bookletPages": list(sheet_format.BOOKLET_PAGES),
                    "rulings": list(sheet_format.RULINGS),
                    "options": list(sheet_format.OPTIONS),
                    "grids": list(sheet_format.GRIDS),
                    "minQuestions": sheet_format.MIN_QUESTIONS,
                    "maxQuestions": sheet_format.MAX_QUESTIONS,
                    "maxMarksRows": dict(sheet_format.MAX_MARKS_ROWS),
                },
                "idCards": {
                    "orientations": list(id_card_format.ORIENTATIONS),
                    "photoPositions": list(id_card_format.PHOTO_POSITIONS),
                    "watermarks": list(id_card_format.WATERMARKS),
                    "maxSignatures": id_card_format.MAX_SIGNATURES,
                    "maxYears": id_card_format.MAX_YEARS,
                    "watermarkLogoMm": templates.ID_CARD_WATERMARK_MM,
                    "maxCards": id_cards.MAX_CARDS,
                    "layouts": list(id_card_html.LAYOUTS),
                },
            },
        })


class CheckView(APIView):
    def get(self, request, school_id, design_id):
        membership = _membership(request, school_id, DESIGN_READERS)
        _section, visible = _design(membership, design_id)
        if not visible:
            return _not_found()
        try:
            problems = services.check(membership.school, design_id)
        except services.NoDraft:
            return _not_found()
        except Rejected as rejected:
            return _rejected(rejected)
        return Response({"ready": not problems, "problems": [p.as_json() for p in problems]})


class PublishView(APIView):
    def post(self, request, school_id, design_id):
        membership = _membership(request, school_id, PUBLISHERS)
        _section, visible = _design(membership, design_id)
        if not visible:
            return _not_found()
        try:
            published = services.publish(membership, design_id)
        except services.NoDraft:
            return _not_found()
        except services.NotReady as not_ready:
            return Response(
                {
                    "code": "design_not_ready",
                    "message": not_ready.problems[0].message,
                    "problems": [p.as_json() for p in not_ready.problems],
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except Rejected as rejected:
            return _rejected(rejected)
        return Response(
            {"version": version_json(published.version, with_design=True), "created": published.created},
            status=status.HTTP_201_CREATED if published.created else status.HTTP_200_OK,
        )


class VersionsView(APIView):
    def get(self, request, school_id, design_id):
        membership = _membership(request, school_id, DESIGN_READERS)
        _section, visible = _design(membership, design_id)
        if not visible:
            return _not_found()
        versions = SchoolDesignVersion.objects.filter(school=membership.school, design_id=design_id).order_by("-number")
        return Response({"versions": [version_json(v) for v in versions[:200]]})


class VersionView(APIView):
    def get(self, request, school_id, design_id, number):
        membership = _membership(request, school_id, DESIGN_READERS)
        _section, visible = _design(membership, design_id)
        if not visible:
            return _not_found()
        version = SchoolDesignVersion.objects.filter(school=membership.school, design_id=design_id, number=number).first()
        if version is None:
            return _not_found()
        return Response({"version": version_json(version, with_design=True)})
