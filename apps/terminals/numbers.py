"""Each member of staff's number on the gate terminals.

A terminal knows people by number, so every member of staff has one. The
school does not have to hand them out: the server gives everybody the next
free number, and the owner or administrator only changes one where a terminal
already has that person enrolled under a different number.

A number given out automatically is never given out twice. When somebody
leaves, their fingerprint may still be on the terminal under their old number;
handing that number to the next person hired would let the one clock in for
the other.
"""

import re

from django.db import transaction

from apps.administration.staff_clock import CLOCKING_ROLES
from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.schools.models import Membership

from . import store

_NUMBER = re.compile(r"^[1-9]\d{0,8}$")


def tidy(value) -> str | None:
    """A terminal number as it is compared: digits, without leading zeros."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    number = str(value).strip().lstrip("0")
    return number if _NUMBER.match(number) else None


def staff_of(school_id):
    return (
        Membership.objects.filter(school_id=school_id, role__in=CLOCKING_ROLES, is_active=True)
        .select_related("user")
        .order_by("created_at", "id")
    )


def build(school_id, old: dict | None, wanted: dict[str, str] | None = None) -> dict:
    """The school's list: everybody on the staff, each with one number.
    `wanted` is what a person at the school asked for, by membership id."""
    before = {item["membershipId"]: item["number"] for item in (old or {}).get("numbers") or []}
    people = list(staff_of(school_id))
    chosen = {str(person.id): (wanted or {}).get(str(person.id)) or before.get(str(person.id)) for person in people}

    holder: dict[str, Membership] = {}
    for person in people:
        number = chosen[str(person.id)]
        if number is None:
            continue
        if number in holder:
            raise Rejected(f"Number {number} is given to both {display_name(holder[number])} and {display_name(person)}.")
        holder[number] = person

    highest = max([int((old or {}).get("highest") or 0), *(int(number) for number in holder)], default=0)
    for person in people:
        if chosen[str(person.id)] is None:
            highest += 1
            chosen[str(person.id)] = str(highest)
    return {
        "id": store.SCHOOL_ID,
        "highest": highest,
        "numbers": [
            {"membershipId": str(person.id), "name": display_name(person), "role": person.role, "number": chosen[str(person.id)]}
            for person in people
        ],
    }


def by_number(school_id) -> dict[str, str]:
    """number -> membership id, for the people on the staff now."""
    listed = store.read(school_id, store.NUMBERS, store.SCHOOL_ID) or {}
    return {item["number"]: item["membershipId"] for item in listed.get("numbers") or []}


def refresh(school_id, *, create: bool = False) -> None:
    """Bring the list up to date with who is on the staff."""
    with transaction.atomic():
        old = store.read(school_id, store.NUMBERS, store.SCHOOL_ID)
        if old is None and not create:
            return  # a school with no terminal has no use for numbers
        fresh = build(school_id, old)
        store.write(school_id, store.NUMBERS, store.SCHOOL_ID, {**(old or {}), **fresh})


def staff_changed(sender, instance, **kwargs):
    """Somebody joined, left or changed role: a school that uses terminals
    gets its list brought up to date."""
    if kwargs.get("raw"):
        return
    refresh(instance.school_id)
