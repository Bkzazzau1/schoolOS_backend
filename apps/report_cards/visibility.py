from apps.owner.jobs import campus
from apps.schools.models import Role
from apps.students.models import GuardianLink, Student

from .models import ReportCard, ReportCardState


def _report_card_from_payload(membership, payload):
    external_id = str(payload.get("id") or "")
    if not external_id:
        return None
    return (
        ReportCard.objects.select_related("academic_class", "student")
        .filter(school=membership.school, external_id=external_id)
        .first()
    )


def report_card_visible_payload(membership, payload):
    item = _report_card_from_payload(membership, payload)
    if item is None:
        return None
    # The school's own people the owner limited to one campus see only that campus's report cards.
    if membership.role not in {Role.STUDENT, Role.PARENT} and not campus.sees_academic_class(membership, item.academic_class):
        return None

    if membership.role in {Role.PROPRIETOR, Role.ADMINISTRATOR}:
        return payload
    if (
        membership.role == Role.PRINCIPAL
        and item.academic_class.section.strip().casefold() == "secondary"
    ):
        return payload
    if membership.role == Role.TEACHER:
        from apps.class_teachers.services import current_class_teacher

        class_teacher = current_class_teacher(item.academic_class, item.term.session, required=False)
        if class_teacher is not None and class_teacher.id == membership.id:
            return payload
        return None

    # Student and Parent never see a report card before the school has
    # released it, and never anyone else's.
    if item.state != ReportCardState.RELEASED:
        return None
    return payload if _is_their_own(membership, item) else None


def _is_their_own(membership, item) -> bool:
    """The pupil the card is about, or one of their linked parents."""
    if membership.role == Role.STUDENT:
        return Student.objects.filter(
            id=item.student_id, school=membership.school, account_user=membership.user
        ).exists()
    if membership.role == Role.PARENT:
        return GuardianLink.objects.filter(account_user=membership.user, student_id=item.student_id).exists()
    return False


def report_card_withdrawn(membership, payload) -> bool:
    """A card the school released and then reopened for correction: the pupil's and their parents' devices drop the
    copy they were given (sync sends it to them as deleted) until the corrected card is released."""
    if membership.role not in {Role.STUDENT, Role.PARENT}:
        return False
    item = _report_card_from_payload(membership, payload)
    if item is None or item.state == ReportCardState.RELEASED:
        return False
    return item.events.filter(action="reopened").exists() and _is_their_own(membership, item)
