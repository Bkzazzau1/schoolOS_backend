"""Signing a lesson plan, or returning it to its teacher (docs/contracts/lesson-plan-signing.md).

A teacher submits a plan; whoever signs its stage (access.py) either signs it, which approves it, or returns it with
what to change. Signing needs the signer's own signature on file (signatures.py): it is frozen on the decision
with their name and title, and printed on the plan from then on. Each decision is kept for good
(LessonPlanReview), for the exact version it was made on.
"""

from django.db import transaction

from apps.core.errors import Rejected

from . import access, signatures
from .constants import RETURNED_KIND, SIGNED_KIND, WAITING_KIND
from .models import LessonPlan, LessonPlanReview, LessonPlanReviewDecision, LessonPlanState


class Refused(Rejected):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _when(plan) -> str:
    return plan.lesson_date.strftime("%a %d %b %Y")


def _lesson(plan) -> str:
    return f"{plan.class_subject.academic_class.name} {plan.class_subject.subject.name}, {_when(plan)}"


def _writers(plan):
    seen, people = set(), []
    for person in (plan.author_membership, plan.submitted_by):
        if person is not None and person.is_active and person.id not in seen:
            seen.add(person.id)
            people.append(person)
    return people


@transaction.atomic
def decide(*, membership, plan_id: str, review_id: str, decision: str, version: int, comment: str = "",
           publish_review_sync: bool = True) -> tuple[LessonPlanReview, bool]:
    """Sign (decision "approved") or return ("needs_changes") one submitted plan. Returns the decision and whether
    it is new; the same request made again returns the decision already made."""
    from .services import _membership_name, _plan_for_school, publish_plan, publish_review, serialize_plan

    found = _plan_for_school(membership.school, plan_id)
    list(LessonPlan.objects.select_for_update().filter(pk=found.pk).values_list("pk", flat=True))
    plan = _plan_for_school(membership.school, plan_id)
    comment = (comment or "").strip()

    earlier = LessonPlanReview.objects.filter(school=membership.school, external_id=review_id).first()
    if earlier is not None:
        if earlier.plan_id == plan.id and earlier.decision == decision and earlier.reviewer_membership_id == membership.id:
            return earlier, False
        raise Refused("rejected", "That request was already used for something else.")
    if not membership.is_active or not access.may_sign(membership, plan):
        raise Refused("not_allowed", "You do not sign this lesson plan.")
    if plan.state != LessonPlanState.SUBMITTED:
        raise Refused("locked", "Only a lesson plan waiting for signing can be signed or returned.")
    if version != plan.version:
        raise Refused("changed", "The lesson plan changed. Reload before signing it.")
    if decision not in LessonPlanReviewDecision.values:
        raise Refused("rejected", "Sign the plan or return it.")
    signature = None
    if decision == LessonPlanReviewDecision.APPROVED:
        signature = signatures.current(membership)
        if signature is None:
            raise Refused("no_signature", "Add your signature first. It is printed on every plan you sign.")
    elif not comment:
        raise Refused("comment_needed", "Explain the changes needed before returning the lesson plan.")

    review = LessonPlanReview.objects.create(
        school=membership.school,
        external_id=review_id,
        plan=plan,
        reviewer_membership=membership,
        plan_version=plan.version,
        plan_snapshot=serialize_plan(plan),
        decision=decision,
        comment=comment,
        signature=signature,
        signer_name=_membership_name(membership)[:160],
        signer_title=access.title_of(membership)[:120],
    )
    plan.state = (
        LessonPlanState.APPROVED if decision == LessonPlanReviewDecision.APPROVED else LessonPlanState.NEEDS_CHANGES
    )
    plan.reviewed_at = review.reviewed_at
    plan.reviewed_by = membership
    plan.review_comment = comment
    plan.save(update_fields=["state", "reviewed_at", "reviewed_by", "review_comment", "updated_at"])
    if publish_review_sync:
        publish_review(review, actor=membership)
    publish_plan(plan, actor=membership)
    _tell_teacher(plan, review)
    return review, True


def _tell_teacher(plan, review) -> None:
    signed = review.decision == LessonPlanReviewDecision.APPROVED
    who = review.signer_name or "The school"
    if signed:
        title = "Your lesson plan was signed"
        message = f"{who} signed your plan for {_lesson(plan)}. You can print it now."
    else:
        title = "Your lesson plan needs changes"
        message = f"{who} returned your plan for {_lesson(plan)}: {review.comment}"
    recipients = _writers(plan)

    def tell():
        from apps.notifications.services import notify_many

        notify_many(recipients, SIGNED_KIND if signed else RETURNED_KIND, title, message[:1000],
                    data={"planId": str(plan.id), "lessonPlanId": plan.external_id})

    transaction.on_commit(tell)


def tell_signers(plan) -> None:
    """After a plan is submitted: tell whoever signs it, once until they have read it, so a week of plans is one
    message and not twenty."""

    def tell():
        from apps.notifications.models import Notification
        from apps.notifications.services import notify_many

        waiting = set(
            Notification.objects.filter(school=plan.school, kind=WAITING_KIND, read_at__isnull=True)
            .values_list("recipient_id", flat=True)
        )
        people = [person for person in access.signers(plan) if person.id not in waiting]
        notify_many(people, WAITING_KIND, "Lesson plans are waiting for your signature",
                    f"The latest is {_lesson(plan)}. Open Lesson Plans to sign them.",
                    data={"planId": str(plan.id)})

    transaction.on_commit(tell)


# -- what the signing screen shows ----------------------------------------------------------------------------------

VIEWS = {
    "waiting": LessonPlanState.SUBMITTED,
    "signed": LessonPlanState.APPROVED,
    "returned": LessonPlanState.NEEDS_CHANGES,
}


def _rows(school):
    return LessonPlan.objects.filter(school=school).select_related(
        "school",
        "timetable_entry__term__session",
        "class_subject__academic_class",
        "class_subject__subject",
        "curriculum_topic",
        "author_membership__user",
        "submitted_by__user",
        "reviewed_by__user",
    )


def listed(membership, view: str) -> list[LessonPlan]:
    state = VIEWS[view]
    rows = _rows(membership.school).filter(state=state)
    if view == "waiting":
        rows = rows.order_by("submitted_at", "lesson_date")
    else:
        rows = rows.order_by("-reviewed_at")
    return [plan for plan in rows[:800] if access.may_sign(membership, plan)][:200]


def opened(membership, plan_id) -> LessonPlan | None:
    try:
        plan = _rows(membership.school).filter(id=plan_id).first()
    except (ValueError, TypeError):
        return None
    return plan if plan is not None and access.may_open(membership, plan) else None


def latest_review(plan) -> LessonPlanReview | None:
    if plan.state not in (LessonPlanState.APPROVED, LessonPlanState.NEEDS_CHANGES):
        return None
    return plan.reviews.filter(plan_version=plan.version).select_related("reviewer_membership__user").first()


def signer_facts(plan) -> dict:
    """Who signed the current version, or who returned it: for the plan's payload and the signing screen."""
    review = latest_review(plan)
    signed = review is not None and review.decision == LessonPlanReviewDecision.APPROVED
    return {
        "signed": signed,
        "signedBy": review.signer_name if signed else None,
        "signedTitle": review.signer_title if signed else None,
        "signedAt": review.reviewed_at.isoformat() if signed else None,
        "reviewerName": review.signer_name if review is not None else None,
        "reviewerTitle": review.signer_title if review is not None else None,
    }


def summary(membership, plan) -> dict:
    from .services import _membership_name, _state_for_client

    entry = plan.timetable_entry
    return {
        "id": str(plan.id),
        "planId": plan.external_id,
        "className": plan.class_subject.academic_class.name,
        "section": plan.class_subject.academic_class.section,
        "subject": plan.class_subject.subject.name,
        "lessonDate": plan.lesson_date.isoformat(),
        "periodNumber": entry.period_number,
        "time": f"{entry.starts_at:%H:%M}-{entry.ends_at:%H:%M}",
        "topic": plan.curriculum_topic.title,
        "teacher": _membership_name(plan.author_membership),
        "state": _state_for_client(plan.state),
        "version": plan.version,
        "submittedAt": plan.submitted_at.isoformat() if plan.submitted_at else None,
        "reviewedAt": plan.reviewed_at.isoformat() if plan.reviewed_at else None,
        **signer_facts(plan),
    }


def detail(membership, plan) -> dict:
    history = [
        {
            "decision": "signed" if review.decision == LessonPlanReviewDecision.APPROVED else "returned",
            "by": review.signer_name,
            "title": review.signer_title,
            "at": review.reviewed_at.isoformat(),
            "version": review.plan_version,
            "comment": review.comment,
        }
        for review in plan.reviews.order_by("-reviewed_at")[:50]
    ]
    waiting = plan.state == LessonPlanState.SUBMITTED
    may = access.may_sign(membership, plan)
    return {
        **summary(membership, plan),
        "term": plan.timetable_entry.term.name,
        "session": plan.timetable_entry.term.session.name,
        "room": plan.timetable_entry.room,
        "objectives": plan.objectives,
        "starter": plan.starter,
        "activities": plan.activities,
        "assessment": plan.assessment,
        "resources": plan.resources,
        "reviewComment": plan.review_comment,
        "history": history,
        "may": {"sign": waiting and may, "return": waiting and may},
        "hasSignature": signatures.current(membership) is not None if waiting and may else None,
    }
