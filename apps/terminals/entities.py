"""The five synced records of the gate terminals, and who may touch each.

- staff_gate_terminal: one per machine, named by its serial number. SkulGen
  activates and deactivates them from its console; the app only reads them.
- staff_gate_order: the owner ordering terminals - or fingerprint readers for a
  phone or tablet (apps.fingerprints) - from SkulGen (an add-on, priced
  separately). SkulGen moves the order on; the owner may cancel it until
  SkulGen starts.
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
from .activation import MAX_TERMINALS

KEEPERS = frozenset({"proprietor", "administrator"})
MAX_OPEN_ORDERS = 3
#: A wall terminal, or a fingerprint reader for a phone or tablet (USB or Bluetooth) or a Windows computer.
ORDER_KINDS = ("terminal", "reader")
_ORDER_ID = re.compile(r"^ORDER-[0-9A-Za-z-]{4,60}$")


class GateTerminalHandler(EntityHandler):
    """Read-only from the app: SkulGen activates and deactivates terminals
    (see activation.py), so `roles` is empty and every write is refused."""

    entity_type = store.TERMINAL

    def visible(self, membership, payload):
        return payload if membership.role in MANAGERS else None


class GateOrderHandler(EntityHandler):
    """The owner ordering terminals from SkulGen. Once placed, only SkulGen
    moves an order on; the owner may still cancel it until SkulGen starts."""

    entity_type = store.ORDER
    roles = frozenset({"proprietor"})

    def visible(self, membership, payload):
        return payload if membership.role in KEEPERS else None

    def clean(self, ctx: MutationContext) -> dict:
        old = ctx.existing
        if old is not None:
            if ctx.payload.get("status") == "cancelled" and old.get("status") in ("requested", "cancelled"):
                if old["status"] == "cancelled":
                    return old
                return {**old, "status": "cancelled", "statusNote": "", "statusChangedAt": ctx.now}
            raise Rejected("Once SkulGen has started on an order it can no longer be changed here. Call SkulGen instead.")
        if not _ORDER_ID.match(ctx.entity_id):
            raise Rejected("This is not an order number.")
        waiting = SyncRecord.objects.filter(
            school_id=ctx.membership.school_id, entity_type=store.ORDER, deleted=False,
            payload__status__in=("requested", "in_progress"),
        )
        if waiting.count() >= MAX_OPEN_ORDERS:
            raise Rejected("You already have orders waiting for SkulGen. SkulGen will be in touch about those first.")
        kind = ctx.payload.get("kind") or "terminal"
        if kind not in ORDER_KINDS:
            raise Rejected("Order wall terminals or fingerprint readers.")
        quantity = ctx.payload.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_TERMINALS:
            raise Rejected(f"Order between 1 and {MAX_TERMINALS} {'readers' if kind == 'reader' else 'terminals'}.")
        phone = re.sub(r"[^\d+]", "", str(ctx.payload.get("contactPhone") or ""))
        if not 7 <= len(phone) <= 16:
            raise Rejected("Give a phone number SkulGen can call you on.")
        note = ctx.payload.get("note")
        return {
            "id": ctx.entity_id,
            "kind": kind,
            "quantity": quantity,
            "contactPhone": phone,
            "note": " ".join(note.split())[:500] if isinstance(note, str) else "",
            "status": "requested",
            "statusNote": "",
            "activatedSerials": [],
            "orderedByMembershipId": str(ctx.membership.id),
            "orderedByName": display_name(ctx.membership),
            "orderedAt": ctx.now,
            "statusChangedAt": ctx.now,
        }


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
