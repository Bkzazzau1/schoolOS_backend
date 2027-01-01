"""Question paper endpoints (docs/contracts/question-papers.md). Papers are not synced records: everything here needs a
connection, and a paper reaches a device only while someone has it open.

- GET  schools/<id>/papers/choices/               what this teacher may set papers for; whether they set or review
- GET  schools/<id>/papers/?view=mine|review|approved   papers, newest first (no questions in the list)
- POST schools/<id>/papers/                       a new draft {requestId, classSubjectId, termId, kind?, title?,
                                                  minutes?, instructions?, examDate?, largeType?, content?}
- GET  schools/<id>/papers/<paper>/               one paper, with its questions, marks, what is missing and history
- POST schools/<id>/papers/<paper>/save/          {version, content?, kind?, title?, minutes?, instructions?, ...}
- POST schools/<id>/papers/<paper>/submit/        {version}  send for review
- POST schools/<id>/papers/<paper>/withdraw/      take it back from review
- POST schools/<id>/papers/<paper>/approve/       {version}  the version the reviewer saw
- POST schools/<id>/papers/<paper>/return/        {version, reason}
- POST schools/<id>/papers/<paper>/reopen/        {reason}  an approved paper back to draft (reason optional for its teacher)
- POST schools/<id>/papers/<paper>/discard/       a draft nobody needs
- GET  schools/<id>/papers/<paper>/pdf/?part=paper|scheme
- GET  schools/<id>/papers/<paper>/answer-sheet/?kind=blank|named&section=<place>
                                                  an approved paper's objective answer sheet (answer_sheet.py)
- GET  schools/<id>/papers/bank/?subjectId=&classId=&topicId=&type=&q=
- GET  schools/<id>/papers/bank/<question>/pictures/<file>/   a bank question's picture, to add to a new paper

Refusals are 422 {"code", "message"}: "rejected", "changed", "locked", "not_ready" (with "problems"),
"not_your_subject", "vault_unavailable". A PDF this server cannot make is 503 "pdf_unavailable" or
"maths_unavailable".
"""

from django.http import HttpResponse
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected
from apps.core.permissions import require_membership

from . import access, answer_sheet, bank, pdf, serializers, services
from .constants import PaperState
from .models import QuestionPaper


def _require(request, school_id):
    membership = require_membership(request.user, school_id, membership_id=request.query_params.get("membership"))
    if not (access.may_set(membership) or access.may_review_any(membership)):
        raise PermissionDenied("Question papers are not available to you.")
    return membership


def _refused(error: Rejected) -> Response:
    body = {"code": getattr(error, "code", "rejected"), "message": error.message, **getattr(error, "extra", {})}
    code = status.HTTP_404_NOT_FOUND if body["code"] == "not_found" else status.HTTP_422_UNPROCESSABLE_ENTITY
    return Response(body, status=code)


def _not_found() -> Response:
    return Response({"code": "not_found", "message": "There is no such paper here."}, status=status.HTTP_404_NOT_FOUND)


def _paper(membership, paper_id) -> QuestionPaper | None:
    paper = (
        QuestionPaper.objects.select_related(
            "class_subject__academic_class", "class_subject__subject", "term__session", "author__user", "school"
        ).filter(school=membership.school, id=paper_id).first()
    )
    return paper if paper is not None and access.may_open(membership, paper) else None


def _listed(membership, view: str):
    rows = QuestionPaper.objects.filter(school=membership.school, discarded_at__isnull=True).select_related(
        "class_subject__academic_class", "class_subject__subject", "term__session", "author__user"
    )
    if view == "mine":
        return list(rows.filter(author=membership)[:200]) if access.may_set(membership) else []
    wanted = PaperState.REVIEW if view == "review" else PaperState.APPROVED
    return [paper for paper in rows.filter(state=wanted)[:400] if access.may_review(membership, paper)][:200]


class ChoicesView(APIView):
    def get(self, request, school_id):
        return Response(serializers.choices(_require(request, school_id)))


class PapersView(APIView):
    def get(self, request, school_id):
        membership = _require(request, school_id)
        view = request.query_params.get("view") or ("mine" if access.may_set(membership) else "review")
        if view not in ("mine", "review", "approved"):
            view = "mine"
        return Response({"view": view, "papers": [serializers.summary(p, membership) for p in _listed(membership, view)]})

    def post(self, request, school_id):
        membership = _require(request, school_id)
        try:
            paper, created = services.create(membership, request.data if isinstance(request.data, dict) else {})
        except Rejected as error:
            return _refused(error)
        paper = _paper(membership, paper.id)
        return Response(serializers.detail(paper, membership), status=201 if created else 200)


class PaperView(APIView):
    def get(self, request, school_id, paper_id):
        membership = _require(request, school_id)
        paper = _paper(membership, paper_id)
        if paper is None:
            return _not_found()
        try:
            return Response(serializers.detail(paper, membership))
        except Rejected as error:
            return _refused(error)


_ACTIONS = {
    "save": services.save,
    "submit": services.submit,
    "withdraw": services.withdraw,
    "approve": services.approve,
    "return": services.return_paper,
    "reopen": services.reopen,
    "discard": services.discard,
}


class PaperActionView(APIView):
    def post(self, request, school_id, paper_id, action):
        membership = _require(request, school_id)
        run = _ACTIONS.get(action)
        if run is None or _paper(membership, paper_id) is None:
            return _not_found()
        try:
            paper = run(membership, paper_id, request.data if isinstance(request.data, dict) else {})
        except Rejected as error:
            return _refused(error)
        if action == "discard":
            return Response({"id": str(paper.id), "discarded": True})
        still_open = _paper(membership, paper.id)
        if still_open is None:
            # A reviewer who sent it back no longer sees it: they are told only where it went.
            return Response({"id": str(paper.id), "state": paper.state, "version": paper.version})
        return Response(serializers.detail(still_open, membership))


def _filename(paper, part: str) -> str:
    words = f"{paper.class_subject.academic_class.name} {paper.class_subject.subject.name} {paper.title or ''}"
    words += " marking scheme" if part == "scheme" else ""
    if paper.state != PaperState.APPROVED:
        words += " DRAFT"
    name = "".join(c if c.isalnum() or c in " ._-" else " " for c in words)
    return " ".join(name.split())[:120] or "question-paper"


class PaperPdfView(APIView):
    def get(self, request, school_id, paper_id):
        membership = _require(request, school_id)
        paper = _paper(membership, paper_id)
        if paper is None:
            return _not_found()
        part = request.query_params.get("part") or "paper"
        if part not in pdf.PARTS:
            return Response({"code": "rejected", "message": "part is paper or scheme."}, status=422)
        try:
            data = pdf.make(paper, part=part)
        except pdf.MathsUnavailable:
            return Response({"code": "maths_unavailable",
                             "message": "This server cannot print maths yet. SkulGen has been told."}, status=503)
        except pdf.RendererUnavailable:
            return Response({"code": "pdf_unavailable", "message": "This server cannot make PDFs just now."}, status=503)
        except Rejected as error:
            return _refused(error)
        services.record_pdf(membership, paper, part=part, draft=paper.state != PaperState.APPROVED)
        response = HttpResponse(data, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{_filename(paper, part)}.pdf"'
        response["Cache-Control"] = "private, no-store"
        return response


class PaperAnswerSheetView(APIView):
    def get(self, request, school_id, paper_id):
        membership = _require(request, school_id)
        paper = _paper(membership, paper_id)
        if paper is None:
            return _not_found()
        try:
            made = answer_sheet.make(
                membership, paper, kind=request.query_params.get("kind") or "blank",
                section=request.query_params.get("section"),
            )
        except pdf.RendererUnavailable:
            return Response({"code": "pdf_unavailable", "message": "This server cannot make PDFs just now."}, status=503)
        except Rejected as error:
            return _refused(error)
        services.record_pdf(membership, paper, part="answer_sheet", draft=False)
        response = HttpResponse(made.data, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{_filename(paper, "paper")} answer sheet.pdf"'
        response["Cache-Control"] = "private, no-store"
        return response


class BankView(APIView):
    def get(self, request, school_id):
        membership = _require(request, school_id)
        query = request.query_params
        try:
            found = bank.search(
                membership, subject_id=query.get("subjectId"), class_id=query.get("classId"),
                topic_id=query.get("topicId"), question_type=query.get("type"), words=query.get("q") or "",
            )
        except Rejected as error:
            return _refused(error)
        return Response({"questions": [serializers.bank_item(item, q, membership) for item, q in found]})


class BankPictureView(APIView):
    def get(self, request, school_id, question_id, asset_id):
        membership = _require(request, school_id)
        found = bank.picture_bytes(membership, question_id, asset_id)
        if found is None:
            return Response({"code": "not_found", "message": "There is no such picture here."}, status=404)
        data, mime_type = found
        response = HttpResponse(data, content_type=mime_type)
        response["Cache-Control"] = "private, no-store"
        return response
