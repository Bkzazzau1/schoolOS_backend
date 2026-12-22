"""What the parents (and the school) are told about fingerprints.

- A pupil recognised at the gate: their parents are told once when they arrive and once
  when they leave, in the SkulGen inbox, with the time.
- A pupil's fingerprint registered or removed by the school: their parents are told,
  with who agreed to it, so a parent who did not agree can remove it at once.
- A parent (or a member of staff) removing fingerprints themselves: the school's owner
  and administrator are told.
"""

from django.utils import timezone

from apps.class_register.models import DayMark, StudentDay
from apps.class_register.services import parents_of
from apps.class_register.telling import day_label
from apps.notifications.services import notify_many
from apps.schools.models import Membership
from apps.terminals.services import school_zone

ATTENDANCE = "attendance"
FINGERPRINT = "fingerprint"


def clock(moment) -> str:
    local = moment.astimezone(school_zone())
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'}"


def tell_gate(student_day: StudentDay, direction: str) -> int:
    """Tell the parents about an arrival or a departure, once each per day."""
    arriving = direction == "in"
    if (student_day.told_arrival if arriving else student_day.told_departure):
        return 0
    moment = student_day.arrived_at if arriving else student_day.left_at
    if moment is None:
        return 0
    student = student_day.student
    first = student.first_name or student.full_name
    when = day_label(student_day.date)
    who = f"{student.full_name}{f' ({student_day.class_name})' if student_day.class_name else ''}"
    if arriving:
        late = student_day.status == DayMark.LATE
        title = f"{first} arrived {'late ' if late else ''}at school"
        message = f"{who} was recognised by fingerprint arriving at school at {clock(moment)} {when}"
        message += ", and is marked late." if late else "."
    else:
        title = f"{first} left school"
        message = f"{who} was recognised by fingerprint leaving school at {clock(moment)} {when}."
    told = 0
    parents = parents_of(student)
    if parents:
        told = notify_many(
            parents,
            ATTENDANCE,
            title,
            message,
            {
                "studentId": student.student_code,
                "date": student_day.date.isoformat(),
                "status": student_day.status,
                "gate": direction,
            },
        )
    fields = ["updated_at"]
    if arriving:
        student_day.told_arrival = True
        fields.append("told_arrival")
        # The arrival message says what the day is, so the register does not say it again.
        if student_day.told_status != student_day.status:
            student_day.told_status = student_day.status
            student_day.told_at = timezone.now()
            fields += ["told_status", "told_at"]
    else:
        student_day.told_departure = True
        fields.append("told_departure")
    student_day.save(update_fields=fields)
    return told


def tell_registered(student, consent_from: str, by_name: str, finger_label: str) -> int:
    parents = parents_of(student)
    if not parents:
        return 0
    first = student.first_name or student.full_name
    return notify_many(
        parents,
        FINGERPRINT,
        f"{first}'s fingerprint was registered at school",
        f"{by_name} registered {student.full_name}'s {finger_label} on the school's fingerprint reader, "
        f"with the agreement of {consent_from}. The school uses it to record when {first} arrives and leaves. "
        "If you did not agree, you can remove it in the app under your child's profile.",
        {"studentId": student.student_code},
    )


def tell_removed_by_school(student, by_name: str) -> int:
    parents = parents_of(student)
    if not parents:
        return 0
    first = student.first_name or student.full_name
    return notify_many(
        parents,
        FINGERPRINT,
        f"{first}'s fingerprints were removed",
        f"{by_name} removed {student.full_name}'s fingerprints from the school's fingerprint reader.",
        {"studentId": student.student_code},
    )


def tell_school_removed(school_id, whose: str, by_name: str) -> int:
    keepers = Membership.objects.filter(
        school_id=school_id, role__in=("proprietor", "administrator"), is_active=True
    ).select_related("school", "user")
    return notify_many(
        keepers,
        FINGERPRINT,
        f"Fingerprints removed: {whose}",
        f"{by_name} removed {whose}'s fingerprints. The fingerprint reader no longer recognises them; "
        "the class register still works as before.",
        {},
    )
