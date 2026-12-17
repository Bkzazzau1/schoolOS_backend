"""The pupils a Teacher is responsible for, delivered privately to that Teacher.

Pupil registration records are visible only to the Administrator, Proprietor and
Principal, so a Teacher's device used to know its classes but never who was in
them. This module publishes one server-generated ``teacher_class_roster`` record
per Teacher membership, listing the actively enrolled pupils of every class the
Teacher currently teaches a subject in or is the class teacher for - and nobody
else. It carries only what a class register needs (no phone, address or date of
birth).
"""

from django.db import transaction
from django.db.models import Q

from apps.academics.models import AcademicClass, TeachingAssignment
from apps.core.errors import Rejected
from apps.schools.models import Membership, Role
from apps.students.models import EnrollmentStatus, StudentEnrollment
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler

from .models import ClassTeacherAssignment

TEACHER_CLASS_ROSTER_ENTITY = "teacher_class_roster"


class TeacherClassRosterHandler(EntityHandler):
    """Read-only, visible only to the Teacher membership it was built for."""

    entity_type = TEACHER_CLASS_ROSTER_ENTITY
    roles = frozenset()

    def authorize(self, ctx) -> None:
        raise Rejected("Teacher class rosters are managed by the SkulGen server.")

    def clean(self, ctx):
        raise Rejected("Teacher class rosters are managed by the SkulGen server.")

    def visible(self, membership, payload):
        if membership.role != Role.TEACHER:
            return None
        if payload.get("teacherMembershipId") != str(membership.id):
            return None
        return payload


def _responsible_classes(teacher: Membership) -> list[tuple]:
    """(academic_class, session) pairs this Teacher currently answers for."""

    pairs = {}
    teaching = TeachingAssignment.objects.filter(
        teacher_membership=teacher, ended_at__isnull=True
    ).select_related("class_subject__academic_class", "class_subject__session")
    for item in teaching:
        requirement = item.class_subject
        pairs[(requirement.academic_class_id, requirement.session_id)] = (
            requirement.academic_class,
            requirement.session,
        )
    form_classes = ClassTeacherAssignment.objects.filter(
        teacher_membership=teacher, ended_at__isnull=True
    ).select_related("academic_class", "session")
    for item in form_classes:
        pairs[(item.academic_class_id, item.session_id)] = (
            item.academic_class,
            item.session,
        )
    return sorted(pairs.values(), key=lambda pair: (pair[0].name, pair[1].name))


def _primary_guardian_name(student) -> str:
    guardians = sorted(
        student.guardians.all(),
        key=lambda item: (not item.is_primary, item.created_at, item.id),
    )
    return guardians[0].name if guardians and guardians[0].is_primary else ""


def _pupils(school, academic_class, session) -> list[dict]:
    enrollments = (
        StudentEnrollment.objects.filter(school=school, status=EnrollmentStatus.ACTIVE)
        .filter(
            Q(
                academic_context__academic_class=academic_class,
                academic_context__session=session,
            )
            # An enrolment made before the school configured its academic
            # calendar has no context yet; its class name is all there is.
            | Q(
                academic_context__isnull=True,
                class_name__iexact=academic_class.name,
            )
        )
        .select_related("student")
        .prefetch_related("student__guardians")
    )
    pupils = {}
    for enrollment in enrollments:
        student = enrollment.student
        pupils[student.student_code] = {
            "id": student.student_code,
            "name": student.full_name,
            "className": academic_class.name,
            "admissionNumber": student.admission_number,
            "gender": student.gender,
            "primaryGuardian": _primary_guardian_name(student),
            "status": "Active",
        }
    return sorted(pupils.values(), key=lambda item: (item["name"], item["id"]))


def teacher_class_roster_payload(teacher: Membership) -> dict:
    return {
        "teacherMembershipId": str(teacher.id),
        "classes": [
            {
                "classId": str(academic_class.id),
                "className": academic_class.name,
                "section": academic_class.section,
                "sessionId": str(session.id),
                "session": session.name,
                "students": _pupils(teacher.school, academic_class, session),
            }
            for academic_class, session in _responsible_classes(teacher)
        ],
    }


@transaction.atomic
def publish_teacher_class_roster(teacher: Membership, *, actor=None) -> None:
    """Create or refresh the Teacher's private roster; a no-op when unchanged."""

    if teacher.role != Role.TEACHER:
        return
    entity_id = str(teacher.id)
    record = (
        SyncRecord.objects.select_for_update()
        .filter(
            school=teacher.school,
            entity_type=TEACHER_CLASS_ROSTER_ENTITY,
            entity_id=entity_id,
        )
        .first()
    )
    if teacher.is_active:
        payload = teacher_class_roster_payload(teacher)
    else:
        # A Teacher who has left keeps no pupil names on any device.
        payload = {"teacherMembershipId": entity_id, "classes": []}
    if record is None:
        if not payload["classes"]:
            return
        SyncRecord.objects.create(
            school=teacher.school,
            entity_type=TEACHER_CLASS_ROSTER_ENTITY,
            entity_id=entity_id,
            payload=payload,
            version=1,
            deleted=False,
            updated_by=actor,
        )
        return
    if record.payload == payload and not record.deleted:
        return
    record.payload = payload
    record.deleted = False
    record.version += 1
    record.updated_by = actor
    record.save(update_fields=["payload", "deleted", "version", "updated_by"])


def teachers_responsible_for(school, *, class_ids=(), class_names=()):
    """Teacher memberships currently answering for any of the given classes."""

    class_ids = [value for value in class_ids if value]
    names = Q()
    for name in class_names:
        if name:
            names |= Q(name__iexact=name)
    wanted = Q(id__in=class_ids)
    if names:
        wanted |= names
    classes = list(
        AcademicClass.objects.filter(wanted, school=school).values_list("id", flat=True)
    )
    if not classes:
        return Membership.objects.none()
    teaching = TeachingAssignment.objects.filter(
        school=school,
        ended_at__isnull=True,
        class_subject__academic_class_id__in=classes,
    ).values_list("teacher_membership_id", flat=True)
    form = ClassTeacherAssignment.objects.filter(
        school=school, ended_at__isnull=True, academic_class_id__in=classes
    ).values_list("teacher_membership_id", flat=True)
    return Membership.objects.filter(
        id__in=set(teaching) | set(form), role=Role.TEACHER
    ).select_related("school", "user")


def publish_rosters_for_enrollment(enrollment) -> None:
    context = getattr(enrollment, "academic_context", None)
    teachers = teachers_responsible_for(
        enrollment.school,
        class_ids=[context.academic_class_id] if context is not None else [],
        class_names=[enrollment.class_name],
    )
    for teacher in teachers:
        publish_teacher_class_roster(teacher)


def publish_rosters_for_student(student) -> None:
    for enrollment in student.enrollments.filter(
        status=EnrollmentStatus.ACTIVE
    ).select_related("school"):
        publish_rosters_for_enrollment(enrollment)
