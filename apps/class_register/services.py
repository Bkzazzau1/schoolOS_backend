"""Calling a class's registers, and the pupil days they make (docs/contracts/attendance-register.md).

A register is the ``class_day_register`` sync record, one per class, day and time of day: id
``<classId>|<YYYY-MM-DD>`` for the morning one, ``<classId>|<YYYY-MM-DD>|afternoon`` and
``...|evening`` for the others. Only the class's own class teacher calls them, and only as many a day as
the head of the class's stage set (``register_times``, published to every member of staff as a
server-made record with the stage as its id). Each pupil's day is published as a server-made
``student_attendance_day`` record, id ``<studentCode>|<YYYY-MM-DD>``, which that pupil's parents (and
the school's leadership) download.
"""

import datetime

from django.db.models import Q
from django.utils import timezone

from apps.academics.models import AcademicClass
from apps.class_teachers.models import ClassTeacherAssignment
from apps.core.errors import Rejected
from apps.schools.models import Membership, Role
from apps.students.models import EnrollmentStatus, GuardianLink, StudentEnrollment
from apps.sync import records

from .models import (
    ClassDayRegister, DayMark, DaySource, RegisterTime, RegisterTimes, StudentDay, StudentSessionMark,
)

REGISTER_ENTITY = "class_day_register"
DAY_ENTITY = "student_attendance_day"
TIMES_ENTITY = "register_times"

#: The registers of a day, in order. A stage calls the first 1, 2 or 3 of them.
SESSIONS = (RegisterTime.MORNING, RegisterTime.AFTERNOON, RegisterTime.EVENING)
#: How many registers a day a stage nobody has set up calls: the morning and the afternoon.
DEFAULT_TIMES = 2
#: The registers a report card's attendance counts. Evening extra lessons are not for every pupil.
COUNTED = (RegisterTime.MORNING, RegisterTime.AFTERNOON)

#: How far back a class teacher may still call (or correct) a register.
BACKDATE_DAYS = 14

_CLASS_TEACHER_CACHE = "_class_register_classes"
_CHILDREN_CACHE = "_class_register_children"


def register_id(class_id, day: datetime.date, session: str = RegisterTime.MORNING) -> str:
    base = f"{class_id}|{day.isoformat()}"
    return base if session == RegisterTime.MORNING else f"{base}|{session}"


def parse_register_id(entity_id: str) -> tuple[str, datetime.date, str]:
    """(class id, day, time of day). A morning register's id names no time, so there is only one id for it."""
    parts = str(entity_id or "").split("|")
    session = parts[2] if len(parts) == 3 else RegisterTime.MORNING
    try:
        if len(parts) not in (2, 3) or (len(parts) == 3 and session not in (RegisterTime.AFTERNOON, RegisterTime.EVENING)):
            raise ValueError
        return parts[0], datetime.date.fromisoformat(parts[1]), session
    except ValueError as error:
        raise Rejected(
            "The register's id must be <classId>|<YYYY-MM-DD>, with |afternoon or |evening for those registers."
        ) from error


def stage_key(stage: str) -> str:
    return (stage or "").strip().casefold()


def times_for(school_id, stage: str) -> int:
    """How many registers a day this stage calls."""
    row = RegisterTimes.objects.filter(school_id=school_id, stage=stage_key(stage)).first()
    return row.times if row else DEFAULT_TIMES


def sessions_for(times: int) -> list[str]:
    return list(SESSIONS[: max(1, min(times, len(SESSIONS)))])


def times_payload(row: RegisterTimes) -> dict:
    return {
        "id": row.stage,
        "stage": row.stage,
        "times": row.times,
        "sessions": sessions_for(row.times),
        "setBy": row.set_by_name,
        "setAt": row.updated_at.isoformat(),
    }


def set_times(membership: Membership, stage: str, times: int) -> RegisterTimes:
    """Keep how many registers a day a stage calls, and tell every teacher's phone."""
    row, _ = RegisterTimes.objects.update_or_create(
        school_id=membership.school_id,
        stage=stage_key(stage),
        defaults={"times": times, "set_by": membership, "set_by_name": person_name(membership)},
    )
    payload = times_payload(row)
    records.write(membership.school, TIMES_ENTITY, payload["id"], payload)
    return row


def day_id(student_code: str, day: datetime.date) -> str:
    return f"{student_code}|{day.isoformat()}"


def person_name(membership: Membership) -> str:
    user = membership.user
    return f"{user.first_name} {user.last_name}".strip() or user.email.split("@")[0]


def class_teacher_class_ids(membership: Membership) -> set[str]:
    """The classes this person is the class teacher of right now, worked out once per request."""
    cached = getattr(membership, _CLASS_TEACHER_CACHE, None)
    if cached is not None:
        return cached
    ids = set()
    if membership.role == Role.TEACHER and membership.is_active:
        ids = {
            str(value)
            for value in ClassTeacherAssignment.objects.filter(
                school_id=membership.school_id, teacher_membership=membership, ended_at__isnull=True
            ).values_list("academic_class_id", flat=True)
        }
    setattr(membership, _CLASS_TEACHER_CACHE, ids)
    return ids


def children_codes(membership: Membership) -> set[str]:
    """The student codes of a Parent's own children at this school, worked out once per request."""
    cached = getattr(membership, _CHILDREN_CACHE, None)
    if cached is not None:
        return cached
    codes = set()
    if membership.role == Role.PARENT and membership.is_active:
        codes = set(
            GuardianLink.objects.filter(
                account_user_id=membership.user_id, student__school_id=membership.school_id
            ).values_list("student__student_code", flat=True)
        )
    setattr(membership, _CHILDREN_CACHE, codes)
    return codes


def term_attendance_percent(student, term) -> int | None:
    """This pupil's attendance for a term, as a report card prints it: of the morning and afternoon registers
    that marked them between the term's first and last day, the share marked present or late. Excused marks
    count neither way. None when no register marked them."""
    marks = StudentSessionMark.objects.filter(
        day__student=student, day__date__gte=term.starts_on, day__date__lte=term.ends_on, session__in=COUNTED,
    ).exclude(status=DayMark.EXCUSED)
    total = marks.count()
    if total == 0:
        return None
    present = marks.filter(status__in=[DayMark.PRESENT, DayMark.LATE]).count()
    return round(present * 100 / total)


def pupils_of(academic_class: AcademicClass, session_id) -> dict:
    """student_code -> Student, for every pupil actively enrolled in the class."""
    enrollments = (
        StudentEnrollment.objects.filter(school_id=academic_class.school_id, status=EnrollmentStatus.ACTIVE)
        .filter(
            Q(academic_context__academic_class=academic_class, academic_context__session_id=session_id)
            # Enrolled before the school set up its academic calendar: the class name is all there is.
            | Q(academic_context__isnull=True, class_name__iexact=academic_class.name)
        )
        .select_related("student")
    )
    return {e.student.student_code: e.student for e in enrollments}


def assignment_for(membership: Membership, class_id: str) -> ClassTeacherAssignment:
    assignment = (
        ClassTeacherAssignment.objects.select_related("academic_class")
        .filter(
            school_id=membership.school_id,
            teacher_membership=membership,
            academic_class_id=class_id,
            ended_at__isnull=True,
        )
        .first()
        if _is_uuid(class_id)
        else None
    )
    if assignment is None:
        raise Rejected("Only this class's class teacher can call its register.")
    return assignment


def check_day(day: datetime.date) -> None:
    today = timezone.localdate()
    if day > today:
        raise Rejected("A register cannot be called for a day that has not come yet.")
    if day < today - datetime.timedelta(days=BACKDATE_DAYS):
        raise Rejected(f"A register older than {BACKDATE_DAYS} days can no longer be changed.")


def _is_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def counts(entries: list[dict]) -> dict:
    result = {mark: 0 for mark in DayMark.values}
    for entry in entries:
        result[entry["status"]] += 1
    return result


def day_status(marks: dict[str, str]) -> str | None:
    """A pupil's day from their marks: the first register's mark, except that a pupil marked absent and
    then present (or late) in a later register came late."""
    taken = [session for session in SESSIONS if session in marks]
    if not taken:
        return None
    first = marks[taken[0]]
    if first == DayMark.ABSENT and any(marks[session] in (DayMark.PRESENT, DayMark.LATE) for session in taken[1:]):
        return DayMark.LATE
    return first


def _settle(student_day: StudentDay, membership: Membership, name: str, now) -> None:
    """Works the day out again from its marks, and publishes it."""
    rows = list(student_day.marks.select_related("register"))
    marks = {row.session: row.status for row in rows}
    status = day_status(marks)
    if status is None:
        # Every mark taken back (an evening register that no longer names them): the day stays what it was.
        publish_day(student_day)
        return
    morning = next((row.register for row in rows if row.session == RegisterTime.MORNING and row.register_id), None)
    student_day.status = status
    student_day.source = DaySource.REGISTER
    student_day.register = morning or next((row.register for row in rows if row.register_id), None)
    student_day.marked_by = membership
    student_day.marked_by_name = name
    student_day.marked_at = now
    student_day.save()
    publish_day(student_day)


def needs_telling(mark: StudentSessionMark) -> bool:
    """The morning register tells parents every mark they were not told yet. The afternoon and evening
    ones tell them only that their child is absent, or that an absence they were told about was a mistake."""
    if mark.session == RegisterTime.MORNING:
        return mark.told_status != mark.status
    if mark.status == DayMark.ABSENT:
        return mark.told_status != DayMark.ABSENT
    return mark.told_status == DayMark.ABSENT


def save_days(membership: Membership, stored: dict) -> list[StudentSessionMark]:
    """Make or update the register, each pupil's mark in it and each pupil's day, from a register just
    stored. Returns the marks the parents have to be told about."""
    class_id, day, session = parse_register_id(stored["id"])
    assignment = assignment_for(membership, class_id)
    academic_class = assignment.academic_class
    now = timezone.now()
    register, _ = ClassDayRegister.objects.update_or_create(
        academic_class=academic_class,
        date=day,
        session=session,
        defaults={"school_id": membership.school_id, "teacher_membership": membership, "submitted_at": now},
    )
    pupils = pupils_of(academic_class, assignment.session_id)
    name = person_name(membership)
    untold, named = [], set()
    for entry in stored["entries"]:
        student = pupils.get(entry["studentId"])
        if student is None:
            continue
        named.add(student.id)
        student_day, _ = StudentDay.objects.get_or_create(
            student=student,
            date=day,
            defaults={
                "school_id": membership.school_id, "status": entry["status"], "source": DaySource.REGISTER,
                "academic_class": academic_class, "class_name": academic_class.name, "register": register,
                "marked_by": membership, "marked_by_name": name, "marked_at": now,
            },
        )
        if student_day.academic_class_id != academic_class.id:
            student_day.academic_class, student_day.class_name = academic_class, academic_class.name
        values = {"status": entry["status"], "register": register, "marked_by": membership,
                  "marked_by_name": name, "marked_at": now}
        mark, _ = StudentSessionMark.objects.update_or_create(
            day=student_day,
            session=session,
            defaults=values,
            # The morning mark is the day's: parents the gate already told "in school" are not told it again.
            create_defaults={**values, "told_status": student_day.told_status if session == RegisterTime.MORNING else ""},
        )
        _settle(student_day, membership, name, now)
        if needs_telling(mark):
            untold.append(mark)
    # A pupil this register named before and no longer does (the evening register marks only those at extra
    # lessons): their mark in it goes.
    for mark in StudentSessionMark.objects.filter(register=register).exclude(day__student_id__in=named).select_related(
        "day__student"
    ):
        student_day = mark.day
        mark.delete()
        _settle(student_day, membership, name, now)
    return untold


def day_payload(student_day: StudentDay) -> dict:
    student = student_day.student
    return {
        "id": day_id(student.student_code, student_day.date),
        "studentId": student.student_code,
        "studentName": student.full_name,
        "classId": str(student_day.academic_class_id or ""),
        "className": student_day.class_name,
        "date": student_day.date.isoformat(),
        "status": student_day.status,
        "source": student_day.source,
        "markedBy": student_day.marked_by_name,
        "markedAt": student_day.marked_at.isoformat(),
        "arrivedAt": student_day.arrived_at.isoformat() if student_day.arrived_at else None,
        "leftAt": student_day.left_at.isoformat() if student_day.left_at else None,
        # How they were marked in each register taken, morning first: {"morning": "present", "afternoon": "absent"}.
        "sessions": {
            mark.session: mark.status
            for mark in sorted(student_day.marks.all(), key=lambda mark: SESSIONS.index(mark.session))
        },
    }


def publish_day(student_day: StudentDay) -> None:
    payload = day_payload(student_day)
    if records.read(student_day.school, DAY_ENTITY, payload["id"]) == payload:
        return
    records.write(student_day.school, DAY_ENTITY, payload["id"], payload)


def parents_of(student) -> list[Membership]:
    user_ids = set(student.guardians.exclude(account_user_id=None).values_list("account_user_id", flat=True))
    if not user_ids:
        return []
    return list(
        Membership.objects.filter(
            user_id__in=user_ids, school_id=student.school_id, role=Role.PARENT, is_active=True
        ).select_related("school", "user")
    )
