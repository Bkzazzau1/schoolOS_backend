from typing import Any

from apps.academics.models import AcademicLifecycleStatus
from apps.core.errors import Rejected
from apps.core.validation import boolean, choice, integer, text
from apps.schools.models import Role
from apps.sync.registry import EntityHandler, MutationContext
from apps.timetable.models import TimetableEntry

from . import access
from .models import LessonPlan, LessonPlanReview, LessonPlanReviewDecision
from .services import (
    LESSON_DELIVERY_ENTITY,
    LESSON_PLAN_ENTITY,
    LESSON_PLAN_REVIEW_ENTITY,
    SYLLABUS_PROGRESS_ENTITY,
    replace_current_sync_payload,
    review_plan,
    serialize_delivery,
    serialize_plan,
    serialize_review,
    teacher_can_view_progress,
    upsert_delivery,
    upsert_plan,
)


class LessonPlanHandler(EntityHandler):
    entity_type = LESSON_PLAN_ENTITY
    roles = frozenset({Role.TEACHER})

    def visible(self, membership, payload):
        if membership.role in {Role.PROPRIETOR, Role.ADMINISTRATOR}:
            return payload
        if (
            membership.role == Role.PRINCIPAL
            and str(payload.get("section") or "").strip().casefold() == "secondary"
        ):
            return payload
        if membership.role == Role.TEACHER and str(membership.id) in {
            str(payload.get("authorMembershipId") or ""),
            str(payload.get("effectiveTeacherId") or ""),
        }:
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        p = ctx.payload
        entity_id = text(p, "id", max_len=128)
        if entity_id != ctx.entity_id:
            raise Rejected("id must match the lesson-plan entity id.")
        return {
            "id": entity_id,
            "timetableEntryId": text(p, "timetableEntryId", max_len=64),
            "lessonDate": text(p, "lessonDate", max_len=10),
            "topicId": text(p, "topicId", max_len=64),
            "action": choice(
                p.get("action"),
                {"saveDraft", "submit"},
                "action",
            ),
            "objectives": text(p, "objectives", max_len=6000, required=False),
            "starter": text(p, "starter", max_len=4000, required=False),
            "activities": text(p, "activities", max_len=10000, required=False),
            "assessment": text(p, "assessment", max_len=6000, required=False),
            "resources": text(p, "resources", max_len=6000, required=False),
        }

    def after_write(self, ctx: MutationContext, stored: dict[str, Any]) -> None:
        plan = upsert_plan(
            membership=ctx.membership,
            payload=stored,
            publish_sync=False,
        )
        canonical = serialize_plan(plan)
        replace_current_sync_payload(
            school=ctx.membership.school,
            entity_type=self.entity_type,
            entity_id=ctx.entity_id,
            payload=canonical,
            actor=ctx.membership,
        )
        stored.clear()
        stored.update(canonical)


class LessonPlanReviewHandler(EntityHandler):
    """A signer's decision sent through sync. Whoever signs plans (access.py) may send one; signing.py decides
    whether they may sign that plan."""

    entity_type = LESSON_PLAN_REVIEW_ENTITY
    roles = frozenset({Role.PRINCIPAL})

    def authorize(self, ctx: MutationContext) -> None:
        if ctx.operation == "delete":
            raise Rejected("This kind of record cannot be deleted.")
        if not access.may_sign_any(ctx.membership):
            raise Rejected("Your role may not change this kind of record.")

    def visible(self, membership, payload):
        if membership.role in {Role.PROPRIETOR, Role.ADMINISTRATOR}:
            return payload
        if str(payload.get("reviewerMembershipId") or "") == str(membership.id):
            return payload
        plan = payload.get("planSnapshot") or {}
        writers = {str(plan.get("authorMembershipId") or ""), str(plan.get("submittedByMembershipId") or "")}
        if access.may_sign_any(membership) and access.may_see_as_signer(
            membership,
            section=str(plan.get("section") or ""),
            class_id=str(plan.get("classId") or ""),
            writers=writers,
        ):
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        if ctx.operation != "create":
            raise Rejected("Lesson-plan reviews are append-only.")
        p = ctx.payload
        entity_id = text(p, "id", max_len=128)
        if entity_id != ctx.entity_id:
            raise Rejected("id must match the lesson-plan-review entity id.")
        decision = p.get("decision")
        if decision == "returned":
            decision = LessonPlanReviewDecision.NEEDS_CHANGES
        return {
            "id": entity_id,
            "planId": text(p, "planId", max_len=128),
            "planVersion": integer(p, "planVersion", minimum=1, maximum=1000000),
            "decision": choice(
                decision,
                set(LessonPlanReviewDecision.values),
                "decision",
            ),
            "comment": text(p, "comment", max_len=4000, required=False),
        }

    def after_write(self, ctx: MutationContext, stored: dict[str, Any]) -> None:
        plan = LessonPlan.objects.filter(
            school=ctx.membership.school,
            external_id=stored["planId"],
        ).first()
        if (
            plan is not None
            and LessonPlanReview.objects.filter(
                plan=plan,
                plan_version=stored["planVersion"],
            ).exists()
        ):
            raise Rejected("This lesson-plan version has already been reviewed.")
        review = review_plan(
            membership=ctx.membership,
            payload=stored,
            publish_review_sync=False,
        )
        canonical = serialize_review(review)
        replace_current_sync_payload(
            school=ctx.membership.school,
            entity_type=self.entity_type,
            entity_id=ctx.entity_id,
            payload=canonical,
            actor=ctx.membership,
        )
        stored.clear()
        stored.update(canonical)


class LessonDeliveryHandler(EntityHandler):
    entity_type = LESSON_DELIVERY_ENTITY
    roles = frozenset({Role.TEACHER})

    def visible(self, membership, payload):
        if membership.role in {Role.PROPRIETOR, Role.ADMINISTRATOR}:
            return payload
        if (
            membership.role == Role.PRINCIPAL
            and str(payload.get("section") or "").strip().casefold() == "secondary"
        ):
            return payload
        if membership.role == Role.TEACHER and str(membership.id) in {
            str(payload.get("teacherId") or ""),
            str(payload.get("currentEffectiveTeacherId") or ""),
        }:
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        p = ctx.payload
        entity_id = text(p, "id", max_len=128)
        if entity_id != ctx.entity_id:
            raise Rejected("id must match the lesson-delivery entity id.")
        return {
            "id": entity_id,
            "timetableEntryId": text(p, "timetableEntryId", max_len=64),
            "lessonDate": text(p, "lessonDate", max_len=10),
            "planId": text(p, "planId", max_len=128),
            "action": choice(
                p.get("action"),
                {"saveDraft", "deliver"},
                "action",
            ),
            "reflection": text(p, "reflection", max_len=8000, required=False),
            "homework": text(p, "homework", max_len=4000, required=False),
            "topicCompleted": boolean(p, "topicCompleted"),
        }

    def after_write(self, ctx: MutationContext, stored: dict[str, Any]) -> None:
        entry = (
            TimetableEntry.objects.filter(
                school=ctx.membership.school,
                external_id=stored["timetableEntryId"],
            )
            .select_related("term")
            .first()
        )
        if entry is None:
            raise Rejected("Timetable lesson does not exist in this school.")
        if entry.term.status != AcademicLifecycleStatus.ACTIVE:
            raise Rejected("Lesson delivery can be changed only in the active academic term.")
        item = upsert_delivery(
            membership=ctx.membership,
            payload=stored,
            publish_sync=False,
        )
        canonical = serialize_delivery(item)
        replace_current_sync_payload(
            school=ctx.membership.school,
            entity_type=self.entity_type,
            entity_id=ctx.entity_id,
            payload=canonical,
            actor=ctx.membership,
        )
        stored.clear()
        stored.update(canonical)


class SyllabusProgressHandler(EntityHandler):
    entity_type = SYLLABUS_PROGRESS_ENTITY
    roles = frozenset()

    def authorize(self, ctx: MutationContext) -> None:
        raise Rejected("Syllabus progress is derived from canonical delivered lessons.")

    def visible(self, membership, payload):
        if membership.role in {Role.PROPRIETOR, Role.ADMINISTRATOR}:
            return payload
        if membership.role == Role.PRINCIPAL:
            if str(payload.get("className") or ""):
                from apps.academics.models import ClassSubject

                item = (
                    ClassSubject.objects.filter(id=payload.get("classSubjectId"))
                    .select_related("academic_class")
                    .first()
                )
                if (
                    item is not None
                    and item.academic_class.section.strip().casefold() == "secondary"
                ):
                    return payload
            return None
        if membership.role == Role.TEACHER and teacher_can_view_progress(
            membership,
            payload.get("classSubjectId"),
        ):
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        raise Rejected("Syllabus progress is server-generated.")


HANDLERS = [
    LessonPlanHandler(),
    LessonPlanReviewHandler(),
    LessonDeliveryHandler(),
    SyllabusProgressHandler(),
]
