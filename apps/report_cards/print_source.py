"""Report cards as SkulGen Print reads them (apps/designs/sources.py).

Only what the school's report card already holds, read from this feature's own records: never recomputed, and never
anything the app sent. Whoever may not see a card here (visibility.report_card_visible_payload) cannot print it.
"""

import uuid

from apps.academics.models import AcademicClass, AcademicTerm, ClassSubject
from apps.assessments.services import grade_bands
from apps.core.errors import Rejected
from apps.designs.sources import ReportCardData, SheetPupil, SheetRoster, SubjectLine
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError
from apps.printing.sources import ClassRoster, Pupil, Term
from apps.students import passport

from .models import ReportCard
from .services import class_roster
from .visibility import report_card_visible_payload, sees_class_cards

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


def _uuid(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def roster_for_print(membership, term_id: str, class_ids: list[str]) -> tuple[Term, list[ClassRoster]]:
    """For a SkulGen Print order (apps/printing/sources.py): each class's roster for the term, with what the check
    before ordering needs to know of each pupil's card. Only classes whose every card this person sees."""
    school = membership.school
    term = AcademicTerm.objects.select_related("session").filter(id=_uuid(term_id), session__school=school).first() \
        if _uuid(term_id) else None
    if term is None:
        raise Rejected("There is no such term.")
    wanted = [found for found in (_uuid(class_id) for class_id in class_ids) if found]
    classes = {str(c.id): c for c in AcademicClass.objects.filter(school=school, id__in=wanted)}
    rosters = []
    for class_id in class_ids:
        academic_class = classes.get(_uuid(class_id) or "")
        if academic_class is None or not sees_class_cards(membership, academic_class):
            raise Rejected("There is no such class, or it is not one you may order for.")
        students = class_roster(academic_class, term)
        cards = {
            card.student_id: card
            for card in ReportCard.objects.filter(school=school, term=term, student__in=students).prefetch_related("lines")
        }
        pupils = []
        for student in students:
            card = cards.get(student.id)
            lines = list(card.lines.all()) if card else []
            pupils.append(Pupil(
                student_id=str(student.id), name=student.full_name, admission_number=student.admission_number or "",
                card_id=card.external_id if card else "", card_state=card.state if card else "",
                missing_scores=card is not None and (not lines or any(line.weighted_percent is None for line in lines)),
                missing_comments=card is not None and not (
                    (card.class_teacher_comment or "").strip() and (card.principal_comment or "").strip()
                ),
                has_photo=passport.of_student(student) is not None,
            ))
        subjects = ClassSubject.objects.filter(session=term.session, academic_class=academic_class, is_active=True) \
            .order_by("subject__name").values_list("subject__name", flat=True)
        rosters.append(ClassRoster(
            class_id=str(academic_class.id), class_name=academic_class.name, section=academic_class.section or "",
            pupils=tuple(pupils), subjects=tuple(dict.fromkeys(subjects)),
        ))
    return Term(id=str(term.id), name=term.name, session=term.session.name, ends_on=term.ends_on), rosters


def roster_for_sheets(membership, term_id: str, class_id: str) -> SheetRoster:
    """For named exam sheets (apps/designs/sources.py): the pupils on the class's roster that term, for whoever sees
    every report card of the class. A pupil who has left is not on it, so gets no sheet."""
    school = membership.school
    term = AcademicTerm.objects.select_related("session").filter(id=_uuid(term_id), session__school=school).first() \
        if _uuid(term_id) else None
    if term is None:
        raise Rejected("There is no such term.")
    academic_class = AcademicClass.objects.filter(school=school, id=_uuid(class_id)).first() if _uuid(class_id) else None
    if academic_class is None or not sees_class_cards(membership, academic_class):
        raise Rejected("There is no such class, or it is not one you may print for.")
    return SheetRoster(
        term_name=term.name, session_name=term.session.name, class_name=academic_class.name,
        section=academic_class.section or "",
        pupils=tuple(
            SheetPupil(name=student.full_name, admission_number=student.admission_number or "")
            for student in class_roster(academic_class, term)
        ),
    )


def sees_classes_for_print(membership, class_ids: list[str]) -> bool:
    """Whether this person sees every report card of all these classes (an order for them is theirs to see)."""
    wanted = {found for found in (_uuid(class_id) for class_id in class_ids) if found}
    classes = list(AcademicClass.objects.filter(school=membership.school, id__in=wanted))
    return len(classes) == len(wanted) and all(sees_class_cards(membership, c) for c in classes)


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
