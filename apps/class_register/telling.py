"""Telling parents about their child's day.

Every morning mark reaches the child's parents in their SkulGen inbox: present, late, absent or
excused. The afternoon and evening registers tell them only that their child is absent (for example,
gone after the morning), or that an absence they were told about was a mistake. An absence is also
emailed to each guardian the school holds an email address for, from SkulGen's sending address in the
school's name, with replies going to the school. When a mark is changed after the parents were told,
they are told it was corrected. Nothing is sent for a mark they have already been told.
"""

import copy
import logging

from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone

from apps.invitations.mail import reply_to_for, sender_for
from apps.notifications.services import notify_many

from .models import DayMark, RegisterTime, StudentDay, StudentSessionMark
from .services import parents_of

logger = logging.getLogger(__name__)

KIND = "attendance"


def day_label(day) -> str:
    today = timezone.localdate()
    if day == today:
        return "today"
    if (today - day).days == 1:
        return "yesterday"
    return f"on {day.strftime('%a')} {day.day} {day.strftime('%b')}"


def words(student_day: StudentDay, *, correction: bool) -> tuple[str, str]:
    student = student_day.student
    first = student.first_name or student.full_name
    when = day_label(student_day.date)
    who = f"{student.full_name} ({student_day.class_name})"
    by = f" by {student_day.marked_by_name}" if student_day.marked_by_name else ""
    title, message = {
        DayMark.PRESENT: (
            f"{first} is in school {when}" if when == "today" else f"{first} was in school {when}",
            f"{who} was marked present in the class register{by} {when}.",
        ),
        DayMark.LATE: (
            f"{first} came late {when}",
            f"{who} was marked late in the class register{by} {when}.",
        ),
        DayMark.ABSENT: (
            f"{first} is absent {when}" if when == "today" else f"{first} was absent {when}",
            f"{who} was marked absent in the class register{by} {when}. "
            "If you did not know about this, please contact the school.",
        ),
        DayMark.EXCUSED: (
            f"{first} is excused {when}" if when == "today" else f"{first} was excused {when}",
            f"{who} was marked excused (away with the school's permission){by} {when}.",
        ),
    }[student_day.status]
    if correction:
        title = f"Correction: {title}"
        message = f"The register was corrected. {message}"
    return title, message


_LATER = {RegisterTime.AFTERNOON: "afternoon", RegisterTime.EVENING: "evening"}


def later_words(mark: StudentSessionMark, *, correction: bool) -> tuple[str, str]:
    """What an afternoon or evening mark says: an absence, or that an absence was a mistake."""
    student_day = mark.day
    student = student_day.student
    first = student.first_name or student.full_name
    when = day_label(student_day.date)
    part = _LATER[mark.session]
    register = "the evening (extra lessons) register" if mark.session == RegisterTime.EVENING else "the afternoon register"
    who = f"{student.full_name} ({student_day.class_name})"
    by = f" by {mark.marked_by_name}" if mark.marked_by_name else ""
    if mark.status == DayMark.ABSENT:
        title = f"{first} is absent this {part}" if when == "today" else f"{first} was absent in the {part} {when}"
        message = (f"{who} was marked absent in {register}{by} {when}. "
                   "If you did not know about this, please contact the school.")
    else:
        title = f"{first} is in school this {part}" if when == "today" else f"{first} was in school in the {part} {when}"
        message = f"{who} was marked {DayMark(mark.status).label.lower()} in {register}{by} {when}."
    if correction:
        title = f"Correction: {title}"
        message = f"The register was corrected. {message}"
    return title, message


def tell_parents(marks: list[StudentSessionMark]) -> int:
    """Tell each mark's parents, in the app; and email absences once the save is final.
    Returns how many parent inboxes were written to."""
    told = 0
    now = timezone.now()
    emails = []
    for mark in marks:
        student_day = mark.day
        correction = bool(mark.told_status)
        if mark.session == RegisterTime.MORNING:
            # The morning mark is the day's own mark, as parents have always been told it.
            title, message = words(_as_day(student_day, mark), correction=correction)
        else:
            title, message = later_words(mark, correction=correction)
        parents = parents_of(student_day.student)
        if parents:
            told += notify_many(
                parents,
                KIND,
                title,
                message,
                {"studentId": student_day.student.student_code, "date": student_day.date.isoformat(),
                 "status": mark.status, "session": mark.session},
            )
        if mark.status == DayMark.ABSENT:
            emails.append((mark.id, title, message))
        mark.told_status = mark.status
        mark.save(update_fields=["told_status", "updated_at"])
        if mark.session == RegisterTime.MORNING:
            student_day.told_status = mark.status
            student_day.told_at = now
            student_day.save(update_fields=["told_status", "told_at", "updated_at"])
    if emails:
        transaction.on_commit(lambda: [email_absence(*item) for item in emails])
    return told


def _as_day(student_day: StudentDay, mark: StudentSessionMark) -> StudentDay:
    """The day as the morning mark has it, for the morning's words (a later register may have moved the day on)."""
    as_marked = copy.copy(student_day)
    as_marked.status = mark.status
    as_marked.marked_by_name = mark.marked_by_name
    return as_marked


def email_absence(mark_id, title: str, message: str) -> int:
    """Email the guardians of a pupil absent from a register. Never raises; returns how many were sent."""
    mark = StudentSessionMark.objects.select_related("day__student", "day__school").filter(id=mark_id).first()
    if mark is None or mark.status != DayMark.ABSENT:
        return 0
    student_day = mark.day
    school = student_day.school
    addresses = sorted(
        {
            email.strip().lower()
            for email in student_day.student.guardians.exclude(email="").values_list("email", flat=True)
            if email and "@" in email
        }
    )
    sent = 0
    for address in addresses:
        body = (
            f"Dear parent,\n\n{message}\n\n"
            f"You can see your child's attendance at any time in the SkulGen app.\n\n{school.name}\n"
        )
        try:
            EmailMultiAlternatives(
                f"{title} - {school.name}", body, sender_for(school), [address], reply_to=reply_to_for(school)
            ).send()
            sent += 1
        except Exception as error:  # noqa: BLE001 - the parent was still told in the app
            logger.warning("Absence email for %s could not be sent: %s", student_day.student_id, type(error).__name__)
    return sent
