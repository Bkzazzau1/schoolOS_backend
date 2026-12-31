"""Report cards as SkulGen Print reads them (apps/designs/sources.py).

Only what the school's report card already holds, read from this feature's own records: never recomputed, and never
anything the app sent. Whoever may not see a card here (visibility.report_card_visible_payload) cannot print it.
"""

from apps.assessments.services import grade_bands
from apps.designs.sources import ReportCardData, SubjectLine
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError
from apps.students import passport

from .models import ReportCard
from .visibility import report_card_visible_payload

_PASSPORT_MAX_BYTES = passport.MAX_BYTES


def _number(value) -> float | None:
    return float(value) if value is not None else None


def read_for_print(membership, card_id: str) -> ReportCardData | None:
    if report_card_visible_payload(membership, {"id": card_id}) is None:
        return None
    item = (
        ReportCard.objects.select_related("student", "term__session", "academic_class")
        .filter(school=membership.school, external_id=card_id)
        .first()
    )
    if item is None:
        return None
    lines = item.lines.select_related("class_subject__subject").order_by("class_subject__subject__name")
    return ReportCardData(
        id=item.external_id,
        state=item.state,
        version=item.version,
        student_name=item.student.full_name,
        student_code=item.student.student_code,
        admission_number=item.student.admission_number or "",
        class_name=item.academic_class.name,
        section=item.academic_class.section or "",
        term=item.term.name,
        session=item.term.session.name,
        subjects=tuple(
            SubjectLine(
                subject=line.class_subject.subject.name,
                percent=_number(line.weighted_percent),
                grade=line.grade or "",
                ca_score=_number(line.ca_score),
                ca_maximum=_number(line.ca_maximum),
                exam_score=_number(line.exam_score),
                exam_maximum=_number(line.exam_maximum),
            )
            for line in lines
        ),
        overall_average=_number(item.overall_average),
        overall_grade=item.overall_grade or "",
        class_position=item.class_position,
        class_size=item.class_size,
        attendance_percent=item.attendance_percent,
        class_teacher_comment=item.class_teacher_comment or "",
        principal_comment=item.principal_comment or "",
        released_at=item.released_at.isoformat() if item.released_at else None,
        grading_key=tuple((letter, float(lowest)) for letter, lowest in grade_bands()),
        passport=_passport(membership, item.student),
    )


def _passport(membership, student) -> bytes | None:
    """The pupil's passport photograph, if this person may see it. A missing one never stops a card printing."""
    if not passport.may_see(membership, student):
        return None
    photo = passport.of_student(student)
    if photo is None:
        return None
    try:
        return get_storage().read_bytes(photo.storage_key, max_bytes=_PASSPORT_MAX_BYTES)
    except MediaStorageError:
        return None
