"""The question bank: every question of an approved paper, kept for reuse in later terms.

A question is kept by subject, class and syllabus topic. Its author sees it at once; the other teachers of that
subject see it only after the paper has been sat (the day after its exam date, or after its term ends), so a paper
never leaks through the bank. The same question approved again is kept once. Opening a paper again takes its
questions out of the bank until it is approved again.

A picture belongs to one paper. To reuse a question with a picture, the app fetches the picture from the bank
(`picture_bytes`) and adds it to the new paper as that paper's own.
"""

import datetime
import hashlib
import json

from django.db.models import Q
from django.utils import timezone

from apps.academics.models import TeachingAssignment
from apps.media.constants import Status
from apps.media.models import MediaAsset
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError

from . import access, content, sealing
from .markup import plain
from .constants import BANK_LIST_LIMIT, PICTURE_CATEGORY, PICTURE_OWNER, QuestionType
from .models import BankQuestion

_MAX_PICTURE_BYTES = 8 * 1024 * 1024


def _fingerprint(question: dict) -> str:
    def strip(item):
        kept = {k: v for k, v in item.items() if k not in ("id", "topicId", "picture")}
        if item.get("picture"):
            kept["picture"] = item["picture"]["size"]
        if "parts" in item:
            kept["parts"] = [strip(part) for part in item["parts"]]
        return kept

    return hashlib.sha256(json.dumps(strip(question), sort_keys=True).encode()).hexdigest()


def visible_from(paper) -> datetime.date:
    sat = paper.exam_date or paper.term.ends_on
    return sat + datetime.timedelta(days=1)


def add_paper(paper, document: dict) -> int:
    """Keep every question of this approved paper. Returns how many were new."""
    subject = paper.class_subject.subject
    added = 0
    for section in document["sections"]:
        for question in section["questions"]:
            fingerprint = _fingerprint(question)
            if BankQuestion.objects.filter(school=paper.school, subject=subject, fingerprint=fingerprint).exists():
                continue
            item = BankQuestion(
                school=paper.school, subject=subject, academic_class=paper.class_subject.academic_class,
                topic_id=question.get("topicId"), question_type=question["type"],
                marks_halves=content.question_halves(question), fingerprint=fingerprint, source_paper=paper,
                author=paper.author, visible_from=visible_from(paper),
            )
            item.sealed_question = sealing.seal_bank(item, question)
            item.save()
            added += 1
    return added


def remove_paper(paper) -> None:
    BankQuestion.objects.filter(source_paper=paper).delete()


def subjects_taught(membership) -> set:
    return set(
        TeachingAssignment.objects.filter(teacher_membership=membership, ended_at__isnull=True)
        .values_list("class_subject__subject_id", flat=True)
    )


def visible(membership):
    """The bank questions this teacher may see."""
    if not access.may_set(membership):
        return BankQuestion.objects.none()
    today = timezone.localdate()
    return BankQuestion.objects.filter(school=membership.school, subject_id__in=subjects_taught(membership)).filter(
        Q(author=membership) | Q(visible_from__lte=today)
    ).select_related("academic_class", "topic", "subject")


def search(membership, *, subject_id=None, class_id=None, topic_id=None, question_type=None, words="") -> list:
    rows = visible(membership)
    try:
        if subject_id:
            rows = rows.filter(subject_id=subject_id)
        if class_id:
            rows = rows.filter(academic_class_id=class_id)
        if topic_id:
            rows = rows.filter(topic_id=topic_id)
    except (ValueError, TypeError):
        return []
    if question_type in QuestionType.values:
        rows = rows.filter(question_type=question_type)
    found = []
    wanted = " ".join((words or "").lower().split())
    for item in rows[: BANK_LIST_LIMIT * 5 if wanted else BANK_LIST_LIMIT]:
        question = sealing.open_bank(item)
        if wanted and wanted not in _searchable(question):
            continue
        found.append((item, question))
        if len(found) >= BANK_LIST_LIMIT:
            break
    return found


def _searchable(question: dict) -> str:
    pieces = [question.get("text", "")] + list(question.get("options") or [])
    pieces += [part.get("text", "") for part in question.get("parts") or []]
    return " ".join(plain(piece) for piece in pieces).lower()


def one(membership, bank_id):
    try:
        return visible(membership).filter(id=bank_id).first()
    except (ValueError, TypeError):
        return None


def picture_bytes(membership, bank_id, asset_id) -> tuple[bytes, str] | None:
    """One picture of a bank question this teacher may see, to add to a paper of their own."""
    item = one(membership, bank_id)
    if item is None:
        return None
    question = sealing.open_bank(item)
    if str(asset_id) not in content.picture_assets({"sections": [{"questions": [question]}]}):
        return None
    asset = MediaAsset.objects.filter(
        school=membership.school, owner_type=PICTURE_OWNER, owner_id=str(item.source_paper_id),
        category=PICTURE_CATEGORY, status__in=[Status.VERIFIED, Status.AVAILABLE], id=asset_id,
    ).first()
    if asset is None:
        return None
    try:
        return get_storage().read_bytes(asset.storage_key, max_bytes=_MAX_PICTURE_BYTES), asset.mime_type
    except MediaStorageError:
        return None
