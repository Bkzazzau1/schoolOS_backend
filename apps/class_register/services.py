"""Calling a class's daily register, and the pupil days it makes.

The register is the ``class_day_register`` sync record, one per class and day, id
``<classId>|<YYYY-MM-DD>``. Only the class's own class teacher calls it. Each pupil's
day is published as a server-made ``student_attendance_day`` record, id
``<studentCode>|<YYYY-MM-DD>``, which that pupil's parents (and the school's
leadership) download.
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

from .models import ClassDayRegister, DayMark, DaySource, StudentDay

REGISTER_ENTITY = "class_day_register"
DAY_ENTITY = "student_attendance_day"

#: How far back a class teacher may still call (or correct) a register.
BACKDATE_DAYS = 14

_CLASS_TEACHER_CACHE = "_class_register_classes"
_CHILDREN_CACHE = "_class_register_children"


def register_id(class_id, day: datetime.date) -> str:
    return f"{class_id}|{day.isoformat()}"


def parse_register_id(entity_id: str) -> tuple[str, datetime.date]:
    class_id, _, raw_day = str(entity_id or "").partition("|")
    try:
        return class_id, datetime.date.fromisoformat(raw_day)
    except ValueError as error:
        raise Rejected("The register's id must be <classId>|<YYYY-MM-DD>.") from error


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


def save_days(membership: Membership, stored: dict) -> list[StudentDay]:
    """Make or update the register and every pupil's day from a register just stored.
    Returns the days whose status the parents have not been told yet."""
    class_id, day = parse_register_id(stored["id"])
    assignment = assignment_for(membership, class_id)
    academic_class = assignment.academic_class
    now = timezone.now()
    register, _ = ClassDayRegister.objects.update_or_create(
        academic_class=academic_class,
        date=day,
        defaults={"school_id": membership.school_id, "teacher_membership": membership, "submitted_at": now},
    )
    pupils = pupils_of(academic_class, assignment.session_id)
    name = person_name(membership)
    untold = []
    for entry in stored["entries"]:
        student = pupils.get(entry["studentId"])
        if student is None:
            continue
        student_day, _ = StudentDay.objects.update_or_create(
            student=student,
            date=day,
            defaults={
                "school_id": membership.school_id,
                "status": entry["status"],
                "source": DaySource.REGISTER,
                "academic_class": academic_class,
                "class_name": academic_class.name,
                "register": register,
                "marked_by": membership,
                "marked_by_name": name,
                "marked_at": now,
            },
        )
        publish_day(student_day)
        if student_day.told_status != student_day.status:
            untold.append(student_day)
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
