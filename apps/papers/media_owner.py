"""A picture in a question is a private media file owned by its paper: `ownerType` "question_paper", `ownerId` the
paper's id, category "question_picture". Whoever may open the paper sees its pictures; only its teacher adds or
removes them, and only while it is a draft.
"""

import uuid

from apps.media.registry import OwnerKind

from . import access
from .constants import PICTURE_OWNER
from .models import QuestionPaper


def _paper(school, paper_id) -> QuestionPaper | None:
    try:
        return QuestionPaper.objects.select_related("class_subject__academic_class", "class_subject__subject").filter(
            school=school, id=uuid.UUID(str(paper_id))
        ).first()
    except ValueError:
        return None


def exists(school, paper_id: str) -> bool:
    return _paper(school, paper_id) is not None


def can_view(membership, paper_id: str) -> bool:
    paper = _paper(membership.school, paper_id)
    return paper is not None and access.may_open(membership, paper)


def can_contribute(membership, paper_id: str) -> bool:
    paper = _paper(membership.school, paper_id)
    return paper is not None and access.may_edit(membership, paper)


def can_manage(membership, paper_id: str, uploaded_by: str | None) -> bool:
    return can_contribute(membership, paper_id)


owner_kind = OwnerKind(
    key=PICTURE_OWNER, exists=exists, can_view=can_view, can_contribute=can_contribute, can_manage=can_manage
)
