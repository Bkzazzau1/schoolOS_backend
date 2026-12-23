"""A finger recognised at one of the school's readers.

The phone or tablet the reader is attached to recognises the finger itself (it holds
the school's templates, so the gate keeps working without the internet) and sends
one ``fingerprint_scan`` record per recognition: whose finger, when, arriving or
leaving, and on which reader. That record is the evidence and is downloaded by
nobody. What it changes:

- a pupil: their day (the same StudentDay the class register fills in). The first
  arrival of the day is the arrival time; the latest departure is the leaving time.
  A pupil the gate sees with no day yet is present - or late, after the time the
  school starts (the resumption time set for staff clock-in). A pupil the register
  already marked absent who then arrives is changed to late. The parents are told
  once about the arrival and once about the departure.
- a member of staff: a recognition filed under the reader's terminal row, so it
  joins the same gate record a wall terminal makes (first in, last out).
"""

import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone

from django.db import transaction
from django.utils import timezone

from apps.administration.staff_clock import PLACE, PLACE_ID
from apps.class_register.models import DayMark, DaySource, StudentDay
from apps.class_register.services import BACKDATE_DAYS, publish_day
from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.terminals import services as terminal_services
from apps.terminals.models import Punch

from . import services, telling
from .models import PersonKind

#: A phone's clock this far ahead of the server's is not believed.
CLOCK_AHEAD_ALLOWED = timedelta(minutes=10)
DIRECTIONS = ("in", "out")
_SCAN_ID = re.compile(r"^SCAN-[0-9A-Za-z-]{4,80}$")
_CLOCK_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _moment(raw) -> datetime:
    if not isinstance(raw, str):
        raise Rejected("The scan has no time.")
    try:
        value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        raise Rejected("The scan's time is not a time.")
    if value.tzinfo is None:
        raise Rejected("The scan's time must say its time zone.")
    return value.astimezone(dt_timezone.utc)


def clean(membership, entity_id: str, raw: dict, now: datetime) -> dict:
    """The scan as it is kept, or a Rejected."""
    if membership.role not in services.OPERATORS:
        raise Rejected("Only the school's owner, administrator, principal or support staff use the fingerprint reader.")
    if not _SCAN_ID.match(entity_id or ""):
        raise Rejected("This is not a scan number.")
    reader_id = raw.get("readerId")
    reader = services.reader_in_use(membership.school_id, reader_id)
    if reader is None:
        raise Rejected("This reader is not one of the school's activated readers.")
    direction = raw.get("direction")
    if direction not in DIRECTIONS:
        raise Rejected("Say whether the person was arriving or leaving.")
    at = _moment(raw.get("at"))
    if at - now > CLOCK_AHEAD_ALLOWED:
        raise Rejected("This phone's clock is ahead of the real time. Correct the phone's date and time.")
    zone = terminal_services.school_zone()
    if at.astimezone(zone).date() < now.astimezone(zone).date() - timedelta(days=BACKDATE_DAYS):
        raise Rejected(f"A scan older than {BACKDATE_DAYS} days is no longer recorded.")
    kind = raw.get("kind")
    person = services.find_person(membership.school_id, kind, raw.get("personId"))
    services.require_on_campus(membership, kind, raw.get("personId"))
    return {
        "id": entity_id,
        "readerId": reader_id,
        "readerLabel": reader.get("label") or "",
        "kind": kind,
        "personId": person.student_code if kind == PersonKind.STUDENT else str(person.id),
        "name": person.full_name if kind == PersonKind.STUDENT else display_name(person),
        "direction": direction,
        "at": at.isoformat().replace("+00:00", "Z"),
        "operatorId": str(membership.id),
        "operatorName": display_name(membership),
        "receivedAt": now.isoformat().replace("+00:00", "Z"),
    }


def apply(membership, stored: dict) -> None:
    """Fold a kept scan into the pupil's day or the member of staff's gate record."""
    at = _moment(stored["at"])
    if stored["kind"] == PersonKind.STUDENT:
        student = services.find_student(membership.school_id, stored["personId"])
        if student is not None:
            pupil_seen(membership, student, at, stored["direction"], stored.get("readerLabel") or "")
        return
    staff = services.find_staff(membership.school_id, stored["personId"])
    if staff is not None:
        staff_seen(membership.school_id, stored["readerId"], stored.get("readerLabel") or "", staff, at)


def resumes_at(school_id) -> time | None:
    place = services.read(school_id, PLACE, PLACE_ID) or {}
    found = _CLOCK_TIME.match(place.get("resumesAt") or "")
    return time(int(found.group(1)), int(found.group(2))) if found else None


def _class_of(student):
    """The pupil's class now: (AcademicClass or None, its name)."""
    enrollment = (
        student.enrollments.filter(ended_at__isnull=True)
        .select_related("academic_context__academic_class")
        .order_by("-started_at")
        .first()
    )
    if enrollment is None:
        return None, ""
    context = getattr(enrollment, "academic_context", None)
    return (context.academic_class if context else None), enrollment.class_name


def pupil_seen(membership, student, at: datetime, direction: str, reader_label: str) -> StudentDay:
    zone = terminal_services.school_zone()
    local = at.astimezone(zone)
    day: date = local.date()
    starts = resumes_at(membership.school_id)
    late = direction == "in" and starts is not None and local.time().replace(second=0, microsecond=0) > starts
    by = f"Fingerprint at the gate{f' ({reader_label})' if reader_label else ''}"
    with transaction.atomic():
        student_day = StudentDay.objects.select_for_update().filter(student=student, date=day).first()
        if student_day is None:
            academic_class, class_name = _class_of(student)
            student_day = StudentDay(
                school_id=membership.school_id,
                student=student,
                date=day,
                status=DayMark.LATE if late else DayMark.PRESENT,
                source=DaySource.GATE,
                academic_class=academic_class,
                class_name=class_name,
                marked_by=membership,
                marked_by_name=by,
                marked_at=timezone.now(),
            )
        elif direction == "in" and student_day.status == DayMark.ABSENT:
            # Marked absent, then arrived: they came late.
            student_day.status = DayMark.LATE
            student_day.marked_by = membership
            student_day.marked_by_name = by
            student_day.marked_at = timezone.now()
        if direction == "in":
            if student_day.arrived_at is None or at < student_day.arrived_at:
                student_day.arrived_at = at
        elif student_day.left_at is None or at > student_day.left_at:
            student_day.left_at = at
        student_day.save()
        publish_day(student_day)
        telling.tell_gate(student_day, direction)
    return student_day


def staff_seen(school_id, reader_id: str, reader_label: str, staff, at: datetime) -> None:
    terminal = services.anchor_for(school_id, reader_id, reader_label)
    Punch.objects.get_or_create(
        terminal=terminal,
        number=f"M{staff.id.hex[:23]}",
        at=at,
        defaults={
            "school_id": school_id,
            "status": 0,
            "verify": 1,  # fingerprint
            "received_at": timezone.now(),
            "membership": staff,
        },
    )
    terminal_services.rebuild_day(school_id, staff.id, at.astimezone(terminal_services.school_zone()).date())
