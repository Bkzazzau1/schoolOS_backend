from typing import Any

from apps.core.errors import Rejected
from apps.core.validation import choice, text
from apps.owner.jobs import campus
from apps.schools.models import Role
from apps.sync.registry import EntityHandler, MutationContext

from .models import DayMark, RegisterTime
from .services import (
    DAY_ENTITY,
    REGISTER_ENTITY,
    TIMES_ENTITY,
    assignment_for,
    check_day,
    children_codes,
    class_teacher_class_ids,
    counts,
    parse_register_id,
    person_name,
    pupils_of,
    save_days,
    sessions_for,
    times_for,
)
from .telling import tell_parents

LEADERSHIP = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL})


class ClassDayRegisterHandler(EntityHandler):
    """The class teacher's register: the morning, afternoon or evening one. Saving it is calling it: every
    pupil it names gets their mark and their day, and their parents are told what they need to know."""

    entity_type = REGISTER_ENTITY
    roles = frozenset({Role.TEACHER})

    def visible(self, membership, payload):
        # Leadership the owner limited to one campus sees only that campus's registers.
        if membership.role in LEADERSHIP and campus.sees_record(membership, payload, "className"):
            return payload
        if payload.get("classId") in class_teacher_class_ids(membership):
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        p = ctx.payload
        entity_id = text(p, "id", max_len=128)
        if entity_id != ctx.entity_id:
            raise Rejected("id must match the register's entity id.")
        class_id, day, session = parse_register_id(entity_id)
        check_day(day)
        assignment = assignment_for(ctx.membership, class_id)
        academic_class = assignment.academic_class
        if not campus.sees_academic_class(ctx.membership, academic_class):
            raise Rejected("You look after one campus only, and this class is not on it.")
        times = times_for(ctx.membership.school_id, academic_class.section)
        if session not in sessions_for(times):
            stage = academic_class.section or "This stage"
            raise Rejected(
                f"{stage} calls {'one register' if times == 1 else f'{times} registers'} a day, so there is no "
                f"{RegisterTime(session).label.lower()} register. The head of {stage} decides how many."
            )
        pupils = pupils_of(academic_class, assignment.session_id)

        raw_entries = p.get("entries")
        if not isinstance(raw_entries, list) or not raw_entries:
            raise Rejected("Mark at least one pupil.")
        entries, seen = [], set()
        for raw in raw_entries:
            if not isinstance(raw, dict):
                raise Rejected("Each register entry must be an object.")
            student_id = text(raw, "studentId", max_len=80)
            if student_id in seen:
                raise Rejected("A pupil appears twice in the register.")
            seen.add(student_id)
            status = choice(raw.get("status"), set(DayMark.values), "status")
            student = pupils.get(student_id)
            if student is None:
                # Moved out of the class since the register was opened: nothing to record for them here.
                continue
            entries.append({"studentId": student_id, "studentName": student.full_name, "status": status})
        if not entries:
            raise Rejected("None of these pupils are in this class any more.")
        entries.sort(key=lambda item: (item["studentName"], item["studentId"]))

        return {
            "id": entity_id,
            "classId": class_id,
            "className": academic_class.name,
            "section": academic_class.section,
            "date": day.isoformat(),
            "session": session,
            "teacherId": str(ctx.membership.id),
            "teacherName": person_name(ctx.membership),
            "submittedAt": ctx.now,
            "entries": entries,
            "counts": counts(entries),
        }

    def after_write(self, ctx: MutationContext, stored: dict[str, Any]) -> None:
        tell_parents(save_days(ctx.membership, stored))


class StudentAttendanceDayHandler(EntityHandler):
    """A pupil's day, made by the server. The pupil's own parents and the school's
    leadership download it; nobody changes it directly."""

    entity_type = DAY_ENTITY
    roles = frozenset()

    def authorize(self, ctx) -> None:
        raise Rejected("A pupil's day comes from the class register.")

    def clean(self, ctx):
        raise Rejected("A pupil's day comes from the class register.")

    def visible(self, membership, payload):
        if membership.role in LEADERSHIP:
            return payload if campus.sees_record(membership, payload, "className") else None
        if membership.role == Role.PARENT and payload.get("studentId") in children_codes(membership):
            return payload
        return None


class RegisterTimesHandler(EntityHandler):
    """How many registers a day a stage calls, made by the server when its head sets it
    (POST attendance/times/). Every member of staff downloads it; nobody changes it through sync."""

    entity_type = TIMES_ENTITY
    roles = frozenset()

    def authorize(self, ctx) -> None:
        raise Rejected("The head of the stage sets how many registers a day it calls.")

    def clean(self, ctx):
        raise Rejected("The head of the stage sets how many registers a day it calls.")

    def visible(self, membership, payload):
        if membership.is_active and membership.role not in (Role.PARENT, Role.STUDENT, Role.ALUMNI):
            return payload
        return None


HANDLERS = [ClassDayRegisterHandler(), StudentAttendanceDayHandler(), RegisterTimesHandler()]
