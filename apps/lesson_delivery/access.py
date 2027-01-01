"""Who signs lesson plans (docs/contracts/lesson-plan-signing.md).

A teacher submits a plan for signing. It goes to the head of its stage:
- the owner, who may sign any plan, from their Lesson Plans screen (`owner.lesson-plans`);
- the principal, for Secondary classes;
- a section head (a `sectionHead` job assignment), for their own stage: the Head of Nursery, or Primary's Headmaster
  or Headmistress;
- anyone the owner gives the duty `lessonplans.sign`, within their stage if they have one.
Someone limited to one campus signs only that campus's classes. Nobody signs a plan they wrote or submitted.
Nobody else signs: not other teachers, not the administrator, not SkulGen's staff.
"""

import uuid

from apps.access.services import has_activity
from apps.owner.jobs import campus
from apps.owner.jobs.access import active_assignments, has_duty, stage_scope_for
from apps.schools.models import Membership, Role
from apps.structure.constants import SECTION
from apps.sync.models import SyncRecord

from .constants import OWNER_SCREEN, SIGN_DUTY, TEACHER_SCREEN
from .models import LessonPlanState

_REMEMBERED = "_lesson_plan_access"


def _remember(membership, name, build):
    cache = membership.__dict__.setdefault(_REMEMBERED, {})
    if name not in cache:
        cache[name] = build()
    return cache[name]


def _same(a: str, b: str) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def stage_of(plan) -> str:
    return plan.class_subject.academic_class.section


def _own_stage(membership) -> str | None:
    if membership.role == Role.PRINCIPAL:
        return "secondary"
    return _remember(membership, "stage", lambda: stage_scope_for(membership))


def _holds_duty(membership) -> bool:
    return _remember(membership, "duty", lambda: has_duty(membership, SIGN_DUTY))


def signs_stage(membership, stage: str) -> bool:
    """Whether this person signs plans of this stage, leaving campus and authorship aside."""
    if not membership.is_active:
        return False
    if membership.role == Role.PROPRIETOR:
        return _remember(membership, "owner_screen", lambda: has_activity(membership, OWNER_SCREEN))
    if membership.role in (Role.PARENT, Role.STUDENT, Role.ALUMNI):
        return False
    own = _own_stage(membership)
    if membership.role == Role.PRINCIPAL:
        return _same(stage, "secondary")
    if own is not None and _same(own, stage):
        return True  # the head of this stage
    if _holds_duty(membership):
        return own is None or _same(own, stage)
    return False


def may_sign_any(membership) -> bool:
    """Whether this person signs plans at all. Which plans they then see still depends on each plan."""
    if not membership.is_active or membership.role in (Role.PARENT, Role.STUDENT, Role.ALUMNI):
        return False
    if membership.role == Role.PROPRIETOR:
        return signs_stage(membership, "")
    if membership.role == Role.PRINCIPAL:
        return True
    return _own_stage(membership) is not None or _holds_duty(membership)


def wrote(membership, plan) -> bool:
    return membership.id in (plan.author_membership_id, plan.submitted_by_id)


def may_sign(membership, plan) -> bool:
    """Whether this person may sign this plan or return it, whatever state it is in now."""
    if wrote(membership, plan):
        return False
    if not campus.sees_class_id(membership, str(plan.class_subject.academic_class_id)):
        return False
    return signs_stage(membership, stage_of(plan))


def may_see_as_signer(membership, *, section: str, class_id: str, writers: set[str]) -> bool:
    """The same from a stored payload: for sync records about plans."""
    if str(membership.id) in writers:
        return False
    if not campus.sees_class_id(membership, class_id):
        return False
    return signs_stage(membership, section)


def writes_plans(membership) -> bool:
    """A teacher with the Lesson Plans screen."""
    return membership.role == Role.TEACHER and membership.is_active and _remember(
        membership, "teacher_screen", lambda: has_activity(membership, TEACHER_SCREEN)
    )


def may_open(membership, plan) -> bool:
    """Whether this person may read the plan and print it: the teacher who wrote it or teaches it now, or someone
    who signs it once it has been sent for signing."""
    if writes_plans(membership) and (wrote(membership, plan) or _teaches_now(membership, plan)):
        return True
    return plan.state != LessonPlanState.DRAFT and may_sign(membership, plan)


def _teaches_now(membership, plan) -> bool:
    from .services import effective_teacher_id

    return effective_teacher_id(plan) == membership.id


def title_of(membership) -> str:
    """What a signature says the signer is: "Principal", "Proprietor", or the title of the job that lets them sign."""
    if membership.role == Role.PROPRIETOR:
        return "Proprietor"
    if membership.role == Role.PRINCIPAL:
        return "Principal"
    jobs = active_assignments(membership)
    for job in jobs:
        if job.get("role") == "sectionHead":
            return head_title(membership.school, job)[:120]
    for job in jobs:
        if SIGN_DUTY in (job.get("duties") or []) and str(job.get("title") or "").strip():
            return str(job["title"]).strip()[:120]
    return membership.get_role_display()


#: Job titles that only say "this person heads a section" (what the app used to fill in): the stage's own title is
#: shown instead.
_GENERIC_HEAD_TITLES = {"", "head of section", "head of a section", "section head"}
_NURSERY_WORDS = ("nursery", "early", "creche", "crèche", "kindergarten", "pre-school", "preschool")
_PRIMARY_HEADS = ("Headmaster", "Headmistress")


def head_title(school, job: dict) -> str:
    """A section head's title as the school calls it. The job's own title, unless it only says "head of section":
    then the stage's. A nursery's head is the Head of Nursery ("Head Teacher", the old default there, reads the same);
    Primary's is the Headmaster or Headmistress the owner named as the section's head, or the Head of Primary when
    the owner has not said which."""
    own = str(job.get("title") or "").strip()
    generic = own.lower() in _GENERIC_HEAD_TITLES or own.lower().startswith("section head (")
    section = SyncRecord.objects.filter(
        school=school, entity_type=SECTION, entity_id=str(job.get("sectionId") or ""), deleted=False
    ).first()
    payload = section.payload if section else {}
    stage = str(payload.get("stage") or "").strip()
    if any(word in stage.lower() for word in _NURSERY_WORDS):
        return "Head of Nursery" if generic or own.lower() == "head teacher" else own
    if not generic:
        return own
    if stage.lower() == "primary":
        named = str(payload.get("leaderTitle") or "").strip()
        same_person = str(payload.get("leaderName") or "").strip() == str(job.get("name") or "").strip()
        return named if named in _PRIMARY_HEADS and same_person else "Head of Primary"
    return f"Head of {stage}" if stage else "Section Head"


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def signers(plan) -> list[Membership]:
    """Everyone who may sign this plan now: whom to tell when it is waiting."""
    school = plan.school
    job_holders = {
        record.payload.get("membershipId")
        for record in SyncRecord.objects.filter(school=school, entity_type="owner_job_assignment", deleted=False)
        if record.payload.get("status") == "active"
    }
    candidates = Membership.objects.filter(school=school, is_active=True).filter(
        role__in=[Role.PROPRIETOR, Role.PRINCIPAL]
    ) | Membership.objects.filter(school=school, is_active=True, id__in=[m for m in job_holders if _is_uuid(m)])
    return [member for member in candidates.distinct().select_related("user") if may_sign(member, plan)]
