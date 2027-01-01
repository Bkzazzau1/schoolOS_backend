"""Lesson plan signing and printing (docs/contracts/lesson-plan-signing.md). Online only: writing and submitting
plans stays in sync (entity `teacher_lesson_plan`); this is for signing them and for their PDF.

- GET  schools/<id>/lesson-plans/signing/?view=waiting|signed|returned   plans for this signer, no plan text
- GET  schools/<id>/lesson-plans/signing/weeks/         the weeks holding plans this person signs, with the classes
- GET  schools/<id>/lesson-plans/signing/pdf/?week=YYYY-MM-DD[&classId=<id>]   every plan they sign that week
- GET  schools/<id>/lesson-plans/signature/             this person's own signature
- POST schools/<id>/lesson-plans/signature/             {picture}: a PNG or JPEG, base64, at most 2 MB
- GET  schools/<id>/lesson-plans/pdf/?week=YYYY-MM-DD   this teacher's plans for the week of that day
- GET  schools/<id>/lesson-plans/pdf/?termId=<id>       ... for every week of a term (no termId: the current one)
- GET  schools/<id>/lesson-plans/<plan>/                one plan, with its decisions and what this person may do
- POST schools/<id>/lesson-plans/<plan>/sign/           {version, requestId}: approve it with this person's signature
- POST schools/<id>/lesson-plans/<plan>/return/         {version, requestId, comment}: send it back to its teacher
- GET  schools/<id>/lesson-plans/<plan>/pdf/            one plan

<plan> is the plan's canonicalPlanId. Refusals are 422 {"code", "message"}: "not_allowed", "locked", "changed",
"no_signature", "comment_needed", "not_a_picture", "too_large", "empty", "nothing_to_print", "rejected". A PDF this
server cannot make is 503 "pdf_unavailable".
"""

from django.http import HttpResponse
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected
from apps.core.permissions import require_membership

from . import access, plan_pdf, signatures, signing
from .models import LessonPlanReviewDecision


def _membership(request, school_id):
    return require_membership(request.user, school_id, membership_id=request.query_params.get("membership"))


def _signer(request, school_id):
    membership = _membership(request, school_id)
    if not access.may_sign_any(membership):
        raise PermissionDenied("Signing lesson plans is not given to you.")
    return membership


def _refused(error: Rejected) -> Response:
    return Response({"code": getattr(error, "code", "rejected"), "message": error.message},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)


def _not_found() -> Response:
    return Response({"code": "not_found", "message": "There is no such lesson plan here."},
                    status=status.HTTP_404_NOT_FOUND)


def _pdf(data: bytes, name: str) -> HttpResponse:
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{plan_pdf.file_name(name)}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


def _unavailable() -> Response:
    return Response({"code": "pdf_unavailable", "message": "This server cannot make PDFs just now."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE)


class SigningView(APIView):
    def get(self, request, school_id):
        membership = _signer(request, school_id)
        view = request.query_params.get("view") or "waiting"
        if view not in signing.VIEWS:
            return Response({"code": "rejected", "message": "view is waiting, signed or returned."}, status=422)
        plans = signing.listed(membership, view)
        return Response({
            "view": view,
            "plans": [signing.summary(membership, plan) for plan in plans],
            "hasSignature": signatures.current(membership) is not None,
        })


class SignerWeeksView(APIView):
    def get(self, request, school_id):
        return Response({"weeks": plan_pdf.signer_weeks(_signer(request, school_id))})


class SignerPdfView(APIView):
    def get(self, request, school_id):
        membership = _signer(request, school_id)
        week = parse_date(request.query_params.get("week") or "")
        if week is None:
            return Response({"code": "rejected", "message": "week is a date: YYYY-MM-DD."}, status=422)
        try:
            plans, title = plan_pdf.signer_plans(membership, week=week, class_id=request.query_params.get("classId"))
            data = plan_pdf.make(membership.school, plans, title=title, teachers=True)
        except plan_pdf.NothingToPrint as error:
            return Response({"code": "nothing_to_print", "message": error.message}, status=422)
        except plan_pdf.RendererUnavailable:
            return _unavailable()
        return _pdf(data, title)


class SignatureView(APIView):
    def get(self, request, school_id):
        return Response(signatures.view(_membership(request, school_id)))

    def post(self, request, school_id):
        membership = _signer(request, school_id)
        try:
            return Response(signatures.save(membership, request.data if isinstance(request.data, dict) else {}))
        except Rejected as error:
            return _refused(error)


class PlanView(APIView):
    def get(self, request, school_id, plan_id):
        membership = _membership(request, school_id)
        plan = signing.opened(membership, plan_id)
        if plan is None:
            return _not_found()
        return Response(signing.detail(membership, plan))


def _text(body, key, limit) -> str:
    value = body.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


class PlanActionView(APIView):
    _DECISIONS = {"sign": LessonPlanReviewDecision.APPROVED, "return": LessonPlanReviewDecision.NEEDS_CHANGES}

    def post(self, request, school_id, plan_id, action):
        membership = _signer(request, school_id)
        if action not in self._DECISIONS:
            return _not_found()
        plan = signing.opened(membership, plan_id)
        if plan is None:
            return _not_found()
        body = request.data if isinstance(request.data, dict) else {}
        request_id = _text(body, "requestId", 128)
        version = body.get("version")
        if not request_id or not isinstance(version, int) or isinstance(version, bool):
            return Response({"code": "rejected", "message": "Send requestId and the version you read."}, status=422)
        try:
            signing.decide(
                membership=membership, plan_id=plan.external_id, review_id=request_id,
                decision=self._DECISIONS[action], version=version, comment=_text(body, "comment", 4000),
            )
        except Rejected as error:
            return _refused(error)
        return Response(signing.detail(membership, signing.opened(membership, plan_id)))


class TeacherPdfView(APIView):
    def get(self, request, school_id):
        membership = _membership(request, school_id)
        if not access.writes_plans(membership):
            raise PermissionDenied("Lesson plans are not available to you.")
        raw_week = request.query_params.get("week")
        week = parse_date(raw_week) if raw_week else None
        if raw_week and week is None:
            return Response({"code": "rejected", "message": "week is a date: YYYY-MM-DD."}, status=422)
        try:
            plans, title = plan_pdf.teacher_plans(membership, week=week, term_id=request.query_params.get("termId"))
            data = plan_pdf.make(membership.school, plans, title=title)
        except plan_pdf.NothingToPrint as error:
            return Response({"code": "nothing_to_print", "message": error.message}, status=422)
        except plan_pdf.RendererUnavailable:
            return _unavailable()
        return _pdf(data, title)


class PlanPdfView(APIView):
    def get(self, request, school_id, plan_id):
        membership = _membership(request, school_id)
        plan = signing.opened(membership, plan_id)
        if plan is None:
            return _not_found()
        name = (f"Lesson plan {plan.class_subject.academic_class.name} {plan.class_subject.subject.name} "
                f"{plan.lesson_date.isoformat()}")
        try:
            data = plan_pdf.make(membership.school, [plan], title=name)
        except plan_pdf.RendererUnavailable:
            return _unavailable()
        return _pdf(data, name)
