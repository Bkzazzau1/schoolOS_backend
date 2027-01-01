"""A question paper from first draft to approval (docs/contracts/question-papers.md, "States").

1. A teacher starts a paper for a class subject they teach (`create`) and writes it (`save`).
2. They send it for review (`submit`) once nothing is missing (content.problems); they may take it back (`withdraw`).
3. A reviewer approves it (`approve`) or sends it back with a reason (`return_paper`). Approval is of the version the
   reviewer saw. An approved paper's questions go into the question bank (bank.py).
4. An approved paper is locked. To change it, the teacher (or a reviewer, with a reason) opens it again (`reopen`):
   it is a draft once more and must be approved again.
5. A draft the teacher no longer wants is discarded (`discard`); it stays in the records, seen by nobody.

Every change raises the paper's version; a change sent with an older version is refused ("changed"), so two
people never overwrite each other. Nothing here tells anyone what a paper is about: notices name no subject.
"""

import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.academics.models import AcademicLifecycleStatus, AcademicTerm, ClassSubject, CurriculumTopic
from apps.core.errors import Rejected
from apps.media.constants import Status
from apps.media.models import MediaAsset

from . import access, bank, content, sealing
from .constants import (
    MAX_INSTRUCTIONS, MAX_MINUTES, MAX_REASON, MAX_TITLE, PICTURE_CATEGORY, PICTURE_OWNER, PaperKind, PaperState,
)
from .models import PaperEvent, QuestionPaper


class Refused(Rejected):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


# -- reading what was sent --------------------------------------------------------------------------------------


def _text(body, key, limit, *, default=""):
    value = body.get(key, default)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Rejected(f"{key} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise Rejected(f"{key} may be at most {limit} characters.")
    return value


def _class_subject(school, value) -> ClassSubject:
    try:
        found = ClassSubject.objects.select_related("session", "academic_class", "subject").filter(
            id=value, session__school=school
        ).first()
    except (ValueError, TypeError):
        found = None
    if found is None:
        raise Rejected("That class subject is not in this school.")
    return found


def _term(class_subject, value) -> AcademicTerm:
    try:
        found = AcademicTerm.objects.filter(id=value, session=class_subject.session).first()
    except (ValueError, TypeError):
        found = None
    if found is None:
        raise Rejected("That term is not in this class subject's session.")
    if found.status == AcademicLifecycleStatus.CLOSED:
        raise Rejected("That term is closed.")
    return found


def topic_ids(class_subject) -> set[str]:
    return {str(pk) for pk in CurriculumTopic.objects.filter(class_subject=class_subject).values_list("id", flat=True)}


def _settings(body, paper=None) -> dict:
    """The paper's own details: kind, title, time allowed, instructions, exam day and large print."""
    out = {}
    if "kind" in body or paper is None:
        kind = body.get("kind") or PaperKind.EXAM
        if kind not in PaperKind.values:
            raise Rejected("A paper is a test, an examination or an assignment.")
        out["kind"] = kind
    if "title" in body or paper is None:
        out["title"] = _text(body, "title", MAX_TITLE)
    if "minutes" in body or paper is None:
        minutes = body.get("minutes", 60)
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 <= minutes <= MAX_MINUTES:
            raise Rejected(f"The time allowed is between 0 and {MAX_MINUTES} minutes.")
        out["minutes"] = minutes
    if "instructions" in body or paper is None:
        out["instructions"] = _text(body, "instructions", MAX_INSTRUCTIONS)
    if "examDate" in body or paper is None:
        value = body.get("examDate")
        if value in (None, ""):
            out["exam_date"] = None
        else:
            try:
                out["exam_date"] = datetime.date.fromisoformat(str(value))
            except ValueError:
                raise Rejected("The exam date must be a date, like 2027-03-15.")
    if "largeType" in body or paper is None:
        value = body.get("largeType")
        if value is None and paper is None:
            value = False
        if not isinstance(value, bool):
            raise Rejected("largeType is true or false.")
        out["large_type"] = value
    return out


def _version(paper, body) -> None:
    if body.get("version") != paper.version:
        raise Refused("changed", "This paper was changed since you opened it. Open it again to see the latest.")


def _reason(body, *, required: bool) -> str:
    reason = _text(body, "reason", MAX_REASON)
    if required and not reason:
        raise Rejected("Say why.")
    return reason


def _event(paper, action, actor, *, reason="", detail=None) -> None:
    PaperEvent.objects.create(paper=paper, action=action, actor=actor, version=paper.version, reason=reason,
                              detail=detail or {})


def _keep(paper, document) -> None:
    paper.sealed_content = sealing.seal_paper(paper, document)
    total = content.marks(document)["total"]
    paper.total_halves = None if total is None else int(total * 2)
    paper.question_count = content.question_count(document)


def _locked(membership, paper_id) -> QuestionPaper:
    """The paper, locked for this change, if this person may see it at all; otherwise "no such paper"."""
    try:
        paper = (
            QuestionPaper.objects.select_for_update()
            .select_related("class_subject__academic_class", "class_subject__subject", "term", "school")
            .filter(school=membership.school, id=paper_id).first()
        )
    except (ValueError, TypeError):
        paper = None
    if paper is None or not access.may_open(membership, paper):
        raise Refused("not_found", "There is no such paper here.")
    return paper


def _after(paper, tell) -> None:
    transaction.on_commit(tell)


# -- the steps --------------------------------------------------------------------------------------------------


def create(membership, body) -> tuple[QuestionPaper, bool]:
    request_id = _text(body, "requestId", 80)
    if not request_id:
        raise Rejected("requestId is required.")
    existing = QuestionPaper.objects.filter(school=membership.school, author=membership, request_id=request_id).first()
    if existing is not None:
        return existing, False
    class_subject = _class_subject(membership.school, body.get("classSubjectId"))
    if not access.may_set_for(membership, class_subject):
        raise Refused("not_your_subject", "You can set papers only for a class subject you teach.")
    term = _term(class_subject, body.get("termId"))
    document = content.clean(body.get("content"), topic_ids=topic_ids(class_subject))
    paper = QuestionPaper(school=membership.school, request_id=request_id, class_subject=class_subject, term=term,
                          author=membership, **_settings(body))
    if paper.large_type is False and "largeType" not in body:
        paper.large_type = class_subject.academic_class.section.strip().lower() == "nursery"
    _keep(paper, document)
    try:
        with transaction.atomic():
            paper.save()
            _event(paper, "created", membership)
    except IntegrityError:
        return QuestionPaper.objects.get(school=membership.school, author=membership, request_id=request_id), False
    return paper, True


@transaction.atomic
def save(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if not access.may_edit(membership, paper):
        raise Refused("locked", "Only a draft you set for a class subject you teach can be changed.")
    _version(paper, body)
    for field, value in _settings(body, paper).items():
        setattr(paper, field, value)
    if "content" in body:
        _keep(paper, content.clean(body.get("content"), topic_ids=topic_ids(paper.class_subject)))
    paper.version += 1
    paper.save()
    return paper


def picture_problems(paper, document) -> list[str]:
    wanted = content.picture_assets(document)
    if not wanted:
        return []
    ready = {
        str(pk) for pk in MediaAsset.objects.filter(
            school=paper.school, owner_type=PICTURE_OWNER, owner_id=str(paper.id), category=PICTURE_CATEGORY,
            status__in=[Status.VERIFIED, Status.AVAILABLE], deleted_at__isnull=True, id__in=list(wanted),
        ).values_list("id", flat=True)
    }
    missing = len(wanted - ready)
    if not missing:
        return []
    return [f"{missing} picture{'s are' if missing > 1 else ' is'} still uploading or missing: add {'them' if missing > 1 else 'it'} again."]


def readiness(paper, document) -> list[str]:
    return content.problems(document) + picture_problems(paper, document)


@transaction.atomic
def submit(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if not access.may_edit(membership, paper):
        raise Refused("locked", "Only a draft you set for a class subject you teach can be sent for review.")
    _version(paper, body)
    problems = readiness(paper, sealing.open_paper(paper))
    if problems:
        raise Refused("not_ready", "Finish the paper first: " + problems[0], problems=problems)
    paper.state = PaperState.REVIEW
    paper.submitted_at = timezone.now()
    paper.return_reason = ""
    paper.version += 1
    paper.save()
    _event(paper, "submitted", membership)

    def tell():
        from apps.notifications.services import notify_many

        notify_many(access.reviewers(paper), "question_paper_review", "A question paper is waiting for your review",
                    "Open Question Papers to review it.", data={"paperId": str(paper.id)})

    _after(paper, tell)
    return paper


@transaction.atomic
def withdraw(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if paper.state != PaperState.REVIEW or paper.author_id != membership.id:
        raise Refused("locked", "Only a paper you sent for review can be taken back.")
    paper.state = PaperState.DRAFT
    paper.version += 1
    paper.save()
    _event(paper, "withdrawn", membership)
    return paper


def _tell_author(paper, kind, title, message) -> None:
    def tell():
        from apps.notifications.services import notify

        notify(paper.author, kind, title, message, data={"paperId": str(paper.id)})

    _after(paper, tell)


@transaction.atomic
def approve(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if paper.state != PaperState.REVIEW or not access.may_review(membership, paper):
        raise Refused("locked", "Only a paper waiting for your review can be approved.")
    _version(paper, body)
    document = sealing.open_paper(paper)
    problems = readiness(paper, document)
    if problems:
        raise Refused("not_ready", "This paper is not complete: " + problems[0], problems=problems)
    paper.state = PaperState.APPROVED
    paper.reviewed_by = membership
    paper.reviewed_at = timezone.now()
    paper.version += 1
    paper.save()
    _event(paper, "approved", membership)
    bank.add_paper(paper, document)
    _tell_author(paper, "question_paper_approved", "Your question paper was approved",
                 "Open Question Papers to download it.")
    return paper


@transaction.atomic
def return_paper(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if paper.state != PaperState.REVIEW or not access.may_review(membership, paper):
        raise Refused("locked", "Only a paper waiting for your review can be sent back.")
    _version(paper, body)
    reason = _reason(body, required=True)
    paper.state = PaperState.DRAFT
    paper.reviewed_by = membership
    paper.reviewed_at = timezone.now()
    paper.return_reason = reason
    paper.version += 1
    paper.save()
    _event(paper, "returned", membership, reason=reason)
    _tell_author(paper, "question_paper_returned", "Your question paper was sent back",
                 "Open Question Papers to see why.")
    return paper


@transaction.atomic
def reopen(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    by_author = paper.author_id == membership.id and access.may_set_for(membership, paper.class_subject)
    if paper.state != PaperState.APPROVED or not (by_author or access.may_review(membership, paper)):
        raise Refused("locked", "Only an approved paper can be opened again, by its teacher or a reviewer.")
    reason = _reason(body, required=not by_author)
    paper.state = PaperState.DRAFT
    paper.return_reason = "" if by_author else reason
    paper.version += 1
    paper.save()
    _event(paper, "reopened", membership, reason=reason)
    bank.remove_paper(paper)
    if not by_author:
        _tell_author(paper, "question_paper_returned", "Your question paper was opened again",
                     "Open Question Papers to see why.")
    return paper


@transaction.atomic
def discard(membership, paper_id, body) -> QuestionPaper:
    paper = _locked(membership, paper_id)
    if paper.state != PaperState.DRAFT or paper.author_id != membership.id:
        raise Refused("locked", "Only a draft you set can be discarded.")
    paper.discarded_at = timezone.now()
    paper.version += 1
    paper.save()
    _event(paper, "discarded", membership)
    return paper


def record_pdf(membership, paper, *, part: str, draft: bool) -> None:
    _event(paper, "pdf", membership, detail={"part": part, "draft": draft})
