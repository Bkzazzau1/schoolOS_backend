"""Pupils as their student ID cards show them, for SkulGen Print (apps/designs/sources.py).

Only what identifies a pupil to the school: their name, current class, admission number and student ID, and their
passport photograph when the person printing may see it. Never their health, family, fees, date of birth or address.
Only pupils at the school now (an active student with a class) get a card, and only ones this person may see.
"""

import uuid

from apps.core.errors import Rejected
from apps.designs.sources import IdCardPupil
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError
from apps.owner.jobs import campus

from . import passport
from .models import EnrollmentStatus, Student, StudentEnrollment, StudentRegistration, StudentStatus


def _uuid(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _photo(membership, student) -> bytes | None:
    if not passport.may_see(membership, student):
        return None
    photo = passport.of_student(student)
    if photo is None:
        return None
    try:
        return get_storage().read_bytes(photo.storage_key, max_bytes=passport.MAX_BYTES)
    except MediaStorageError:
        return None


def _enrollments(students) -> dict:
    found = {}
    for enrollment in (
        StudentEnrollment.objects.filter(student__in=students, status=EnrollmentStatus.ACTIVE)
        .order_by("student_id", "-started_at", "-id")
    ):
        found.setdefault(enrollment.student_id, enrollment)
    return found


def _may_have_card(membership, student, enrollment) -> bool:
    return (
        student is not None and student.status == StudentStatus.ACTIVE and enrollment is not None
        and campus.sees_student(membership, student)
    )


def id_card_holders(membership, student_ids) -> set[str]:
    """Which of these pupils (by student id) can get an ID card now, printed by this person: the check before a
    plastic card order."""
    students = list(Student.objects.filter(
        school=membership.school, id__in=[found for found in (_uuid(key) for key in student_ids) if found]
    ))
    enrollments = _enrollments(students)
    return {str(s.id) for s in students if _may_have_card(membership, s, enrollments.get(s.id))}


def id_card_pupils(membership, *, registration_ids=(), student_ids=()) -> list[IdCardPupil]:
    """The pupils named by their registration ids (what the app knows them by) or their student ids, in that order.
    Raises Rejected, saying how many, when any is not a pupil at the school now that this person may see."""
    school = membership.school
    wanted: list[tuple[str, Student | None]] = []
    if registration_ids:
        by_registration = {
            registration.registration_id: registration.student
            for registration in StudentRegistration.objects.filter(
                school=school, registration_id__in=list(registration_ids), student__isnull=False
            ).select_related("student")
        }
        wanted += [(key, by_registration.get(key)) for key in registration_ids]
    if student_ids:
        by_id = {
            str(student.id): student
            for student in Student.objects.filter(
                school=school, id__in=[found for found in (_uuid(key) for key in student_ids) if found]
            )
        }
        wanted += [(key, by_id.get(_uuid(key) or "")) for key in student_ids]

    enrollments = _enrollments([student for _key, student in wanted if student is not None])

    pupils, missing = [], 0
    for _key, student in wanted:
        enrollment = enrollments.get(student.id) if student is not None else None
        if not _may_have_card(membership, student, enrollment):
            missing += 1
            continue
        pupils.append(IdCardPupil(
            student_id=str(student.id),
            name=student.full_name,
            class_name=enrollment.class_name,
            section=enrollment.academic_section,
            admission_number=student.admission_number or "",
            student_code=student.student_code,
            passport=_photo(membership, student),
        ))
    if missing:
        raise Rejected(
            "This pupil is not at the school on the server, or is not one you may print for."
            if len(wanted) == 1 else
            f"{missing} of these {len(wanted)} pupils are not at the school on the server, or are not ones you may "
            "print for. Let the app finish syncing and try again."
        )
    return pupils
