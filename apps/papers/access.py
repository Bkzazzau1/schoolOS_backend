"""Who may do what with question papers (docs/features/print.md 10.1 and 10.2).

- A teacher sets papers for the class subjects they teach now, from their Question Papers screen
  (`teacher.question-papers`). Only they change their paper, and only while it is a draft.
- Reviewers approve a paper or send it back, and open the papers waiting for them and the approved ones:
  - the owner, from their Question Papers screen (`owner.question-papers`);
  - the principal, for Secondary classes;
  - a section head (a `sectionHead` job assignment), for their own stage;
  - anyone the owner gives the duty `papers.approve`, within their stage if they have one.
  Someone limited to one campus reviews only that campus's classes. Nobody reviews their own paper.
- Nobody else opens a paper: not other teachers, not the administrator, not SkulGen's staff.
"""

import uuid

from apps.access.services import has_activity
from apps.academics.models import TeachingAssignment
from apps.owner.jobs import campus
from apps.owner.jobs.access import has_duty, stage_scope_for
from apps.schools.models import Membership, Role
from apps.sync.models import SyncRecord

from .constants import APPROVE_DUTY, OWNER_SCREEN, TEACHER_SCREEN, PaperState

_REMEMBERED = "_papers_access"


def _remember(membership, name, build):
    cache = membership.__dict__.setdefault(_REMEMBERED, {})
    if name not in cache:
        cache[name] = build()
    return cache[name]


def _same(a: str, b: str) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def stage_of(paper) -> str:
    return paper.class_subject.academic_class.section


def may_set(membership) -> bool:
    """Whether this person sets papers at all (a teacher with the screen)."""
    return membership.role == Role.TEACHER and _remember(
        membership, "screen", lambda: has_activity(membership, TEACHER_SCREEN)
    )


def teaches(membership, class_subject) -> bool:
    return TeachingAssignment.objects.filter(
        class_subject=class_subject, teacher_membership=membership, ended_at__isnull=True
    ).exists()


def may_set_for(membership, class_subject) -> bool:
    return (
        may_set(membership) and teaches(membership, class_subject)
        and class_subject.is_active and class_subject.academic_class.is_active and class_subject.subject.is_active
    )


def _own_stage(membership) -> str | None:
    if membership.role == Role.PRINCIPAL:
        return "secondary"
    return _remember(membership, "stage", lambda: stage_scope_for(membership))


def _reviews_stage(membership, stage: str) -> bool:
    """Whether this person reviews papers of this stage, leaving campus and authorship aside."""
    if membership.role == Role.PROPRIETOR:
        return _remember(membership, "owner_screen", lambda: has_activity(membership, OWNER_SCREEN))
    own = _own_stage(membership)
    if membership.role == Role.PRINCIPAL and _same(stage, "secondary"):
        return True
    if own is not None and membership.role != Role.PRINCIPAL and _same(own, stage):
        return True  # a section head of this stage
    if _remember(membership, "duty", lambda: has_duty(membership, APPROVE_DUTY)):
        return own is None or _same(own, stage)
    return False


def may_review_any(membership) -> bool:
    """Whether this person reviews papers at all: the owner with the screen, the principal, a section head, or
    someone with the duty. What they then see still depends on each paper."""
    if membership.role == Role.PROPRIETOR:
        return _reviews_stage(membership, "")
    if membership.role == Role.PRINCIPAL:
        return True
    if _own_stage(membership) is not None:
        return True
    return _remember(membership, "duty", lambda: has_duty(membership, APPROVE_DUTY))


def may_review(membership, paper) -> bool:
    if paper.author_id == membership.id or paper.discarded_at is not None:
        return False
    if not campus.sees_class_id(membership, str(paper.class_subject.academic_class_id)):
        return False
    return _reviews_stage(membership, stage_of(paper))


def may_open(membership, paper) -> bool:
    """Whether this person may see the paper's questions at all."""
    if paper.discarded_at is not None:
        return False
    if paper.author_id == membership.id:
        return may_set(membership)
    return paper.state in (PaperState.REVIEW, PaperState.APPROVED) and may_review(membership, paper)


def may_edit(membership, paper) -> bool:
    return (
        paper.state == PaperState.DRAFT and paper.author_id == membership.id and paper.discarded_at is None
        and may_set_for(membership, paper.class_subject)
    )


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def reviewers(paper) -> list[Membership]:
    """Everyone who may review this paper now: whom to tell when it is waiting."""
    school = paper.school
    job_holders = {
        record.payload.get("membershipId")
        for record in SyncRecord.objects.filter(school=school, entity_type="owner_job_assignment", deleted=False)
        if record.payload.get("status") == "active"
    }
    candidates = Membership.objects.filter(school=school, is_active=True).filter(
        role__in=[Role.PROPRIETOR, Role.PRINCIPAL]
    ) | Membership.objects.filter(school=school, is_active=True, id__in=[m for m in job_holders if _is_uuid(m)])
    return [member for member in candidates.distinct() if may_review(member, paper)]
