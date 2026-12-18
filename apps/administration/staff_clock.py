"""Staff clocking in and out from their own phone.

A member of staff confirms it is them with the phone's own fingerprint (or
screen lock) and the app sends one record for the day: when they arrived,
when they left, and - if the phone gave one - where the phone was. The
fingerprint itself never leaves the phone and nothing biometric is stored
here; the server only learns which kind of check the phone made.

What the server decides, never the app:
- whose record it is (the signed-in membership, named in the record id);
- the person's name and role on it;
- when each press reached the server, and whether that was long after the
  time the phone claims (a clock-in made offline and sent later);
- how far the phone was from the place the school set, and whether that
  counts as "at school";
- that an arrival or a departure, once recorded, is never changed.

Nothing here judges anybody. A late arrival or a clock-in from somewhere else
is written down as what it is, for a person at the school to look at - the
same rule the rest of staff attendance follows.
"""

import math
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone

from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.schoollife.framework import MANAGERS, SchoolLifeHandler, Spec
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

DAY = "staff_clock_day"
PLACE = "staff_clock_place"
PLACE_ID = "school"

#: Everyone the school employs. The owner does not clock in at their own school.
CLOCKING_ROLES = frozenset({"administrator", "principal", "teacher", "accountant", "staff", "driver"})
VERIFIED_BY = ("biometric", "device_lock")

#: A press reaching the server this long after the time on the phone was made offline and sent later.
SENT_LATE_AFTER = timedelta(minutes=15)
#: A phone whose clock is further ahead than this is refused, not believed.
CLOCK_AHEAD_ALLOWED = timedelta(minutes=5)
#: How old a day may be when its record finally arrives.
OLDEST_DAY = timedelta(days=14)
#: A phone's own stated uncertainty is allowed for, up to this many metres.
MAX_ACCURACY_ALLOWANCE = 150

_CLOCK_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

PLACE_SPEC = Spec(
    PLACE,
    manage=frozenset({"proprietor", "administrator"}),
    read=MANAGERS | CLOCKING_ROLES,
)


def _number(raw: dict, key: str, low: float, high: float) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Rejected(f"{key} must be a number.")
    if not low <= value <= high:
        raise Rejected(f"{key} must be between {low:g} and {high:g}.")
    return float(value)


class ClockPlaceHandler(SchoolLifeHandler):
    """Where the school is, how near counts as being there, and when the day
    starts. One record per school."""

    def clean(self, ctx: MutationContext) -> dict:
        if ctx.entity_id != PLACE_ID:
            raise Rejected("A school has one clock-in place.")
        stored = super().clean(ctx)
        resumes = stored.get("resumesAt") or ""
        if resumes and not (isinstance(resumes, str) and _CLOCK_TIME.match(resumes)):
            raise Rejected("resumesAt must be a time like 07:30.")
        return {
            "id": PLACE_ID,
            "lat": _number(stored, "lat", -90, 90),
            "lng": _number(stored, "lng", -180, 180),
            "radiusM": int(_number(stored, "radiusM", 50, 2000)),
            "resumesAt": resumes,
            "setByName": display_name(ctx.membership),
            **{key: stored[key] for key in ("createdByMembershipId", "createdAt", "updatedByMembershipId", "updatedAt")},
        }


def _metres_between(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return round(6_371_000 * 2 * math.asin(min(1.0, math.sqrt(a))))


def _moment(raw, label: str) -> datetime:
    if not isinstance(raw, str):
        raise Rejected(f"{label} is required.")
    try:
        value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        raise Rejected(f"{label} is not a time.")
    if value.tzinfo is None:
        raise Rejected(f"{label} must say its time zone.")
    return value.astimezone(dt_timezone.utc)


class StaffClockHandler(EntityHandler):
    entity_type = DAY
    roles = CLOCKING_ROLES

    def visible(self, membership, payload):
        if membership.role in MANAGERS or payload.get("membershipId") == str(membership.id):
            return payload
        return None

    def clean(self, ctx: MutationContext) -> dict:
        raw, old = ctx.payload, ctx.existing
        now = _moment(ctx.now, "now")
        day = raw.get("date") if old is None else old["date"]
        try:
            on = date.fromisoformat(day if isinstance(day, str) else "")
        except ValueError:
            raise Rejected("date must be a day like 2026-09-14.")
        if ctx.entity_id != f"{ctx.membership.id}_{day}":
            raise Rejected("You can only clock yourself in.")

        if old is None:
            if not now.date() - OLDEST_DAY <= on <= now.date() + timedelta(days=1):
                raise Rejected("That day is too long ago to clock in for.")
            stored = {
                "id": ctx.entity_id,
                "membershipId": str(ctx.membership.id),
                "name": display_name(ctx.membership),
                "role": ctx.membership.role,
                "date": day,
                **self._press(ctx, "in", now),
            }
            if not raw.get("outAt"):
                return stored
            # A whole day worked offline arrives as one record: in and out together.
        else:
            stored = dict(old)
            if not raw.get("outAt"):
                return stored  # the same clock-in sent again: nothing to change
            if old.get("outAt"):
                if raw.get("outAt") == old["outAt"]:
                    return stored
                raise Rejected("You have already clocked out for this day.")
        leaving = self._press(ctx, "out", now)
        if _moment(leaving["outAt"], "outAt") <= _moment(stored["inAt"], "inAt"):
            raise Rejected("Clocking out must come after clocking in.")
        stored.update(leaving)
        return stored

    def _press(self, ctx: MutationContext, which: str, now: datetime) -> dict:
        """One press of the button - arriving or leaving - as the server records it."""
        raw = ctx.payload
        at = _moment(raw.get(f"{which}At"), f"{which}At")
        if at - now > CLOCK_AHEAD_ALLOWED:
            raise Rejected("This phone's clock is ahead of the real time. Correct the phone's date and time, then try again.")
        verified = raw.get(f"{which}VerifiedBy")
        if verified not in VERIFIED_BY:
            raise Rejected("Confirm it is you with this phone's fingerprint or screen lock first.")
        press = {
            f"{which}At": at.isoformat().replace("+00:00", "Z"),
            f"{which}ReceivedAt": ctx.now,
            f"{which}SentLate": now - at > SENT_LATE_AFTER,
            f"{which}VerifiedBy": verified,
            f"{which}Place": None,
            f"{which}DistanceM": None,
            f"{which}AtSchool": None,
        }
        where = raw.get(f"{which}Place")
        if isinstance(where, dict):
            lat, lng = _number(where, "lat", -90, 90), _number(where, "lng", -180, 180)
            accuracy = int(_number(where, "accuracyM", 0, 100_000)) if where.get("accuracyM") is not None else None
            press[f"{which}Place"] = {"lat": lat, "lng": lng, "accuracyM": accuracy}
            place = (
                SyncRecord.objects.filter(school_id=ctx.membership.school_id, entity_type=PLACE, entity_id=PLACE_ID, deleted=False)
                .values_list("payload", flat=True)
                .first()
            )
            if place:
                distance = _metres_between(lat, lng, place["lat"], place["lng"])
                press[f"{which}DistanceM"] = distance
                press[f"{which}AtSchool"] = distance <= place["radiusM"] + min(accuracy or 0, MAX_ACCURACY_ALLOWANCE)
        return press
