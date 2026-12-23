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

Making it hard to cheat, without buying equipment:
- the school's own Wi-Fi router is the anchor. The owner or administrator
  registers it once (by its hardware address, which a home router or a phone
  hotspot given the same name does not have); at every press the phone
  reports which routers it can hear and the server says whether the school's
  was among them. The phone only has to be in range - no password, and the
  router needs no internet;
- each phone carries its own id. A person clocking from a different phone
  than last time, or one phone clocking for two people on the same day, is
  written on the record, with the other person's name;
- a phone running a fake-location app says so, and that is written down too;
- where the school has set a place or a Wi-Fi and the phone sent no position
  or no Wi-Fi reading, the record says "not checked" rather than nothing.
None of this blocks a clock-in. Every one of them is a flag on the record.

Nothing here judges anybody. A late arrival or a clock-in from somewhere else
is written down as what it is, for a person at the school to look at - the
same rule the rest of staff attendance follows.
"""

import math
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone

from apps.core.errors import Rejected
from apps.owner.jobs import campus
from apps.schoollife.community.common import display_name
from apps.schoollife.framework import MANAGERS, SchoolLifeHandler, Spec
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

DAY = "staff_clock_day"
PLACE = "staff_clock_place"
PLACE_ID = "school"

#: Everyone the school employs. The owner does not clock in at their own school.
CLOCKING_ROLES = frozenset({"administrator", "principal", "teacher", "accountant", "staff", "driver"})
#: "web" is the website: signed in, with no fingerprint to check. Accepted, and always shown as a flag.
VERIFIED_BY = ("biometric", "device_lock", "web")

#: A press reaching the server this long after the time on the phone was made offline and sent later.
SENT_LATE_AFTER = timedelta(minutes=15)
#: A phone whose clock is further ahead than this is refused, not believed.
CLOCK_AHEAD_ALLOWED = timedelta(minutes=5)
#: How old a day may be when its record finally arrives.
OLDEST_DAY = timedelta(days=14)
#: A phone's own stated uncertainty is allowed for, up to this many metres.
MAX_ACCURACY_ALLOWANCE = 150

_CLOCK_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ROUTER = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
#: Routers a school may register, and routers a phone may report hearing at one press.
MAX_SCHOOL_ROUTERS = 10
MAX_HEARD = 60

WIFI_SEEN, WIFI_NOT_SEEN, WIFI_NOT_CHECKED = "seen", "not_seen", "not_checked"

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
        routers, known = [], set()
        for item in stored.get("wifi") or []:
            address = _router(item.get("bssid") if isinstance(item, dict) else None)
            if address is None:
                raise Rejected("A school Wi-Fi must be named by its router address.")
            if address not in known:
                known.add(address)
                routers.append({"bssid": address, "name": " ".join(str(item.get("name") or "").split())[:64]})
        if len(routers) > MAX_SCHOOL_ROUTERS:
            raise Rejected(f"A school can register up to {MAX_SCHOOL_ROUTERS} Wi-Fi routers.")
        return {
            "id": PLACE_ID,
            "wifi": routers,
            "lat": _number(stored, "lat", -90, 90),
            "lng": _number(stored, "lng", -180, 180),
            "radiusM": int(_number(stored, "radiusM", 50, 2000)),
            "resumesAt": resumes,
            "setByName": display_name(ctx.membership),
            **{key: stored[key] for key in ("createdByMembershipId", "createdAt", "updatedByMembershipId", "updatedAt")},
        }


    def visible(self, membership, payload):
        seen = super().visible(membership, payload)
        if seen is None or membership.role in MANAGERS:
            return seen
        # Staff learn that the school checks its Wi-Fi, not which router to imitate.
        return {**{key: value for key, value in seen.items() if key != "wifi"}, "checksWifi": bool(seen.get("wifi"))}


def _router(value) -> str | None:
    address = value.strip().lower() if isinstance(value, str) else ""
    return address if _ROUTER.match(address) else None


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
        if payload.get("membershipId") == str(membership.id):
            return payload
        # A manager the owner limited to one campus sees only the days of that campus's staff.
        if membership.role in MANAGERS and campus.sees_member(membership, payload.get("membershipId")):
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
        leaving = self._press(ctx, "out", now, earlier=stored)
        if _moment(leaving["outAt"], "outAt") <= _moment(stored["inAt"], "inAt"):
            raise Rejected("Clocking out must come after clocking in.")
        stored.update(leaving)
        return stored

    def _press(self, ctx: MutationContext, which: str, now: datetime, earlier: dict | None = None) -> dict:
        """One press of the button - arriving or leaving - as the server records it.
        `earlier` is the same day's arrival when this press is the departure."""
        raw = ctx.payload
        at = _moment(raw.get(f"{which}At"), f"{which}At")
        if at - now > CLOCK_AHEAD_ALLOWED:
            raise Rejected("This phone's clock is ahead of the real time. Correct the phone's date and time, then try again.")
        verified = raw.get(f"{which}VerifiedBy")
        if verified not in VERIFIED_BY:
            raise Rejected("Confirm it is you with this phone's fingerprint or screen lock first.")
        place = (
            SyncRecord.objects.filter(school_id=ctx.membership.school_id, entity_type=PLACE, entity_id=PLACE_ID, deleted=False)
            .values_list("payload", flat=True)
            .first()
        )
        press = {
            f"{which}At": at.isoformat().replace("+00:00", "Z"),
            f"{which}ReceivedAt": ctx.now,
            f"{which}SentLate": now - at > SENT_LATE_AFTER,
            f"{which}VerifiedBy": verified,
            f"{which}Place": None,
            f"{which}DistanceM": None,
            f"{which}AtSchool": None,
            f"{which}Mocked": False,
            **self._wifi(raw.get(f"{which}WifiHeard"), which, place),
            **self._phone(ctx, raw.get(f"{which}Device"), which, earlier),
        }
        where = raw.get(f"{which}Place")
        if isinstance(where, dict):
            lat, lng = _number(where, "lat", -90, 90), _number(where, "lng", -180, 180)
            accuracy = int(_number(where, "accuracyM", 0, 100_000)) if where.get("accuracyM") is not None else None
            press[f"{which}Place"] = {"lat": lat, "lng": lng, "accuracyM": accuracy}
            press[f"{which}Mocked"] = where.get("mocked") is True
            if place:
                distance = _metres_between(lat, lng, place["lat"], place["lng"])
                press[f"{which}DistanceM"] = distance
                press[f"{which}AtSchool"] = distance <= place["radiusM"] + min(accuracy or 0, MAX_ACCURACY_ALLOWANCE)
        return press

    @staticmethod
    def _wifi(heard, which: str, place: dict | None) -> dict:
        """Whether the phone could hear one of the school's own routers. Only
        the answer is kept - never the list of everything else in range."""
        routers = {item["bssid"]: item["name"] for item in (place or {}).get("wifi") or []}
        if not routers:
            return {f"{which}Wifi": None, f"{which}WifiName": ""}
        if not isinstance(heard, list):
            return {f"{which}Wifi": WIFI_NOT_CHECKED, f"{which}WifiName": ""}
        for item in heard[:MAX_HEARD]:
            address = _router(item.get("bssid") if isinstance(item, dict) else item)
            if address in routers:
                return {f"{which}Wifi": WIFI_SEEN, f"{which}WifiName": routers[address]}
        return {f"{which}Wifi": WIFI_NOT_SEEN, f"{which}WifiName": ""}

    @staticmethod
    def _phone(ctx: MutationContext, device, which: str, earlier: dict | None) -> dict:
        """Which phone this was, whether it is the person's usual one, and
        whether anybody else has clocked with it today."""
        device = device.strip()[:64] if isinstance(device, str) else ""
        answer = {f"{which}Device": device, f"{which}NewDevice": False, f"{which}SharedWith": ""}
        if not device:
            return answer
        days = SyncRecord.objects.filter(school_id=ctx.membership.school_id, entity_type=DAY, deleted=False)
        if earlier is not None:
            usual = earlier.get("inDevice") or ""
        else:
            last = (
                days.filter(entity_id__startswith=f"{ctx.membership.id}_")
                .exclude(entity_id=ctx.entity_id)
                .order_by("-entity_id")
                .values_list("payload", flat=True)
                .first()
            ) or {}
            usual = last.get("outDevice") or last.get("inDevice") or ""
        answer[f"{which}NewDevice"] = bool(usual) and usual != device
        today = ctx.entity_id.rsplit("_", 1)[-1]
        for other in days.filter(entity_id__endswith=f"_{today}").exclude(entity_id=ctx.entity_id).values_list("payload", flat=True):
            if device in (other.get("inDevice"), other.get("outDevice")):
                answer[f"{which}SharedWith"] = other.get("name") or "another member of staff"
                break
        return answer
