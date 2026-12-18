"""The four synced records of the gate terminals, and who may touch each.

- staff_gate_terminal: one per machine, named by its serial number. The owner
  or administrator adds and removes them.
- staff_gate_numbers: the one list of who has which number on the terminals.
  The server fills it in; the owner or administrator may change a number.
  Staff receive only their own line.
- staff_gate_day: one person's gate record for one day. Only a terminal makes
  these. Nobody - not the owner either - can write one from the app.
- staff_gate_status: whether each terminal is talking, and the numbers that
  belong to nobody yet. Written by the server, read by the people in charge.
"""

import re

from django.utils import timezone

from apps.administration.staff_clock import CLOCKING_ROLES
from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.schoollife.framework import MANAGERS
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

from . import numbers, services, store
from .models import Terminal

KEEPERS = frozenset({"proprietor", "administrator"})
MAX_TERMINALS = 10
_SERIAL = re.compile(r"^[A-Z0-9]{4,32}$")


class GateTerminalHandler(EntityHandler):
    entity_type = store.TERMINAL
    roles = KEEPERS
    allow_delete = True

    def visible(self, membership, payload):
        return payload if membership.role in MANAGERS else None

    def clean(self, ctx: MutationContext) -> dict:
        serial = ctx.entity_id.strip().upper()
        if serial != ctx.entity_id or not _SERIAL.match(serial):
            raise Rejected("Type the serial number exactly as it is printed on the terminal: letters and numbers only.")
        old = ctx.existing
        if old is None:
            listed = SyncRecord.objects.filter(school_id=ctx.membership.school_id, entity_type=store.TERMINAL, deleted=False)
            if listed.count() >= MAX_TERMINALS:
                raise Rejected(f"A school can register up to {MAX_TERMINALS} terminals.")
        name = ctx.payload.get("name")
        return {
            "id": serial,
            "name": " ".join(name.split())[:64] if isinstance(name, str) else "",
            "addedByName": (old or {}).get("addedByName") or display_name(ctx.membership),
            "addedAt": (old or {}).get("addedAt") or ctx.now,
        }

    def after_write(self, ctx: MutationContext, stored: dict) -> None:
        school_id = ctx.membership.school_id
        terminal = Terminal.objects.select_for_update().filter(serial=stored["id"]).first()
        if terminal is None:
            Terminal.objects.create(school_id=school_id, serial=stored["id"], name=stored["name"])
        elif terminal.school_id == school_id:
            terminal.name = stored["name"]
            terminal.save(update_fields=["name"])
        elif store.read(terminal.school_id, store.TERMINAL, terminal.serial) is not None:
            raise Rejected("This terminal is already registered to another school. Check the serial number.")
        else:
            # Its last school removed it: the machine has changed hands, and starts clean.
            terminal.delete()
            Terminal.objects.create(school_id=school_id, serial=stored["id"], name=stored["name"])
        numbers.refresh(school_id, create=True)
        services.refresh_status(school_id)


class GateNumbersHandler(EntityHandler):
    entity_type = store.NUMBERS
    roles = KEEPERS

    def visible(self, membership, payload):
        if membership.role in MANAGERS:
            return payload
        if membership.role not in CLOCKING_ROLES:
            return None
        own = [item for item in payload.get("numbers") or [] if item.get("membershipId") == str(membership.id)]
        return {"id": payload.get("id"), "numbers": own} if own else None

    def clean(self, ctx: MutationContext) -> dict:
        if ctx.entity_id != store.SCHOOL_ID:
            raise Rejected("A school has one list of terminal numbers.")
        asked = ctx.payload.get("numbers")
        if not isinstance(asked, list):
            raise Rejected("numbers must be a list.")
        wanted = {}
        for item in asked[:2000]:
            if not isinstance(item, dict) or not isinstance(item.get("membershipId"), str):
                raise Rejected("Each number must say whose it is.")
            number = numbers.tidy(item.get("number"))
            if number is None:
                raise Rejected("A terminal number is 1 to 9 digits, and not zero.")
            wanted[item["membershipId"]] = number
        fresh = numbers.build(ctx.membership.school_id, ctx.existing, wanted)
        return {**fresh, "updatedByName": display_name(ctx.membership), "updatedAt": ctx.now}

    def after_write(self, ctx: MutationContext, stored: dict) -> None:
        services.match_waiting(ctx.membership.school_id, timezone.now())


class GateDayHandler(EntityHandler):
    """Read-only from the app: `roles` is empty, so every write is refused."""

    entity_type = store.DAY

    def visible(self, membership, payload):
        if membership.role in MANAGERS or payload.get("membershipId") == str(membership.id):
            return payload
        return None


class GateStatusHandler(EntityHandler):
    entity_type = store.STATUS

    def visible(self, membership, payload):
        return payload if membership.role in MANAGERS else None
