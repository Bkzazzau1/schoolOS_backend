"""What happens to a punch once a terminal has sent it.

Every punch is kept. The ones whose number belongs to somebody on the staff
become that person's gate record for the day - the first recognition of the
day is the arrival, the latest one the departure - and that record is what
the app downloads. Nobody can write a gate record from the app: it only ever
comes from a terminal.

The ones whose number belongs to nobody yet wait. When the school says whose
number it is, they are matched and the days are filled in. A punch that has
been matched is never moved to somebody else afterwards.
"""

import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max

from apps.schoollife.community.common import display_name
from apps.schools.models import Membership
from apps.sync.models import SyncRecord

from . import numbers, store
from .models import Punch, Terminal

#: How the terminal recognised the person, from the code it sends.
RECOGNISED_BY = {0: "password", 1: "fingerprint", 2: "card", 3: "password", 4: "card", 15: "face", 25: "palm"}
#: A punch reaching the server this long after it was made was kept on the terminal and sent later.
SENT_LATE_AFTER = timedelta(minutes=15)
#: A terminal whose clock is further ahead than this is not believed.
CLOCK_AHEAD_ALLOWED = timedelta(minutes=10)
#: Two recognitions closer together than this are one arrival, not an arrival and a departure.
SAME_VISIT = timedelta(minutes=2)
#: How far back a number matched today reaches for punches that were waiting.
WAITING_KEPT = timedelta(days=31)
#: How often "this terminal is alive" is written where the app reads it.
TELL_EVERY = timedelta(minutes=10)
MAX_LINES = 5000
MAX_WAITING_SHOWN = 30

_LINE = re.compile(r"^(\S+)\s+(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\s*(.*)$")


def school_zone() -> ZoneInfo:
    return ZoneInfo(settings.TIME_ZONE)


def _stamp(moment: datetime | None) -> str | None:
    return moment.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z") if moment else None


def find_terminal(serial) -> Terminal | None:
    """The registered terminal with this serial, if a school still lists it."""
    serial = serial.strip().upper() if isinstance(serial, str) else ""
    if not serial:
        return None
    terminal = Terminal.objects.filter(serial=serial).first()
    if terminal is None or store.read(terminal.school_id, store.TERMINAL, serial) is None:
        return None
    return terminal


def heard(terminal: Terminal, now: datetime) -> None:
    """The terminal spoke. The app is told at most every few minutes."""
    terminal.last_seen_at = now
    tell = terminal.told_at is None or now - terminal.told_at >= TELL_EVERY
    if tell:
        terminal.told_at = now
    terminal.save(update_fields=["last_seen_at", "told_at"])
    if tell:
        refresh_status(terminal.school_id)


def _parse(line: str, zone: ZoneInfo):
    """One line of an attendance upload: number, moment, status code, verify code."""
    parts = [part.strip() for part in line.split("\t")]
    if len(parts) < 2:
        found = _LINE.match(line.strip())
        if not found:
            return None
        parts = [found.group(1), found.group(2), *found.group(3).split()]
    number = numbers.tidy(parts[0])
    try:
        at = datetime.fromisoformat(parts[1].replace("T", " ")).replace(tzinfo=zone)
    except ValueError:
        return None
    if number is None:
        return None

    def code(index: int) -> int:
        raw = parts[index] if len(parts) > index else ""
        return int(raw) if raw.isdigit() and int(raw) < 30000 else 0

    return number, at, code(2), code(3)


def take_punches(terminal: Terminal, body: str, now: datetime, stamp: str = "") -> int:
    """Store an attendance upload. Returns how many lines the terminal may
    consider delivered - every line it sent, readable or not, so it never
    sends the same unreadable line for ever."""
    lines = [line for line in body.splitlines() if line.strip()][:MAX_LINES]
    zone = school_zone()
    with transaction.atomic():
        whose = numbers.by_number(terminal.school_id)
        days: set[tuple[str, date]] = set()
        ahead, latest, waiting = False, terminal.last_punch_at, False
        for line in lines:
            parsed = _parse(line, zone)
            if parsed is None:
                continue
            number, at, status, verify = parsed
            if at - now > CLOCK_AHEAD_ALLOWED:
                ahead = True
                continue
            membership_id = whose.get(number)
            _, created = Punch.objects.get_or_create(
                terminal=terminal,
                number=number,
                at=at,
                defaults={
                    "school_id": terminal.school_id, "status": status, "verify": verify,
                    "received_at": now, "membership_id": membership_id,
                },
            )
            if not created:
                continue
            latest = at if latest is None or at > latest else latest
            if membership_id:
                days.add((membership_id, at.astimezone(zone).date()))
            else:
                waiting = True
        for membership_id, day in days:
            rebuild_day(terminal.school_id, membership_id, day)
        terminal.last_punch_at, terminal.clock_ahead, terminal.last_seen_at, terminal.told_at = latest, ahead, now, now
        if stamp:
            terminal.attlog_stamp = stamp[:32]
        terminal.save(update_fields=["last_punch_at", "clock_ahead", "last_seen_at", "told_at", "attlog_stamp"])
        refresh_status(terminal.school_id)
    return len(lines)


def match_waiting(school_id, now: datetime) -> None:
    """The school has just said whose numbers are whose: fill in the punches
    that were waiting for an owner."""
    zone = school_zone()
    with transaction.atomic():
        whose = numbers.by_number(school_id)
        days: set[tuple[str, date]] = set()
        waiting = Punch.objects.filter(
            school_id=school_id, membership=None, at__gte=now - WAITING_KEPT, number__in=list(whose)
        )
        for punch in waiting:
            punch.membership_id = whose[punch.number]
            punch.save(update_fields=["membership"])
            days.add((punch.membership_id, punch.at.astimezone(zone).date()))
        for membership_id, day in days:
            rebuild_day(school_id, membership_id, day)
        refresh_status(school_id)


def rebuild_day(school_id, membership_id, day: date) -> None:
    """One person's gate record for one day, from every punch of theirs on it."""
    zone = school_zone()
    start = datetime.combine(day, time.min, tzinfo=zone)
    punches = list(
        Punch.objects.filter(school_id=school_id, membership_id=membership_id, at__gte=start, at__lt=start + timedelta(days=1))
        .select_related("terminal")
        .order_by("at", "id")
    )
    person = Membership.objects.select_related("user").filter(id=membership_id).first()
    if not punches or person is None:
        return
    first, last = punches[0], punches[-1]
    record_id = f"{membership_id}_{day.isoformat()}"
    payload = {
        "id": record_id,
        "membershipId": str(membership_id),
        "name": display_name(person),
        "role": person.role,
        "date": day.isoformat(),
        "punches": len(punches),
        **_side("in", first),
        **_side("out", last if last.at - first.at >= SAME_VISIT else None),
    }
    store.write(school_id, store.DAY, record_id, payload)


def _side(which: str, punch: Punch | None) -> dict:
    if punch is None:
        return {f"{which}At": None, f"{which}By": "", f"{which}Terminal": "", f"{which}SentLate": False}
    return {
        f"{which}At": _stamp(punch.at),
        f"{which}By": RECOGNISED_BY.get(punch.verify, "other"),
        f"{which}Terminal": punch.terminal.name or punch.terminal.serial,
        f"{which}SentLate": punch.received_at - punch.at > SENT_LATE_AFTER,
    }


def refresh_status(school_id) -> None:
    """What the owner and administrator see about the terminals themselves:
    whether each one is talking, and which numbers belong to nobody yet."""
    listed = set(
        SyncRecord.objects.filter(school_id=school_id, entity_type=store.TERMINAL, deleted=False).values_list("entity_id", flat=True)
    )
    terminals = {
        terminal.serial: {
            "lastHeardAt": _stamp(terminal.told_at),
            "lastPunchAt": _stamp(terminal.last_punch_at),
            "clockAhead": terminal.clock_ahead,
        }
        for terminal in Terminal.objects.filter(school_id=school_id, serial__in=listed).order_by("serial")
    }
    since = datetime.now(dt_timezone.utc) - WAITING_KEPT
    waiting = (
        Punch.objects.filter(school_id=school_id, membership=None, at__gte=since)
        .values("number")
        .annotate(count=Count("id"), last=Max("at"))
        .order_by("-last")[:MAX_WAITING_SHOWN]
    )
    payload = {
        "id": store.SCHOOL_ID,
        "terminals": terminals,
        "unmatched": [{"number": row["number"], "count": row["count"], "lastAt": _stamp(row["last"])} for row in waiting],
    }
    if terminals or store.read(school_id, store.STATUS, store.SCHOOL_ID) is not None:
        store.write(school_id, store.STATUS, store.SCHOOL_ID, payload)
