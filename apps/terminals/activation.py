"""SkulGen activating gate terminals, and the schools' orders for them.

A terminal is an add-on, paid for separately from the subscription. A school
does not add one itself: the owner orders it in the app, SkulGen agrees the
price, sets the machine up to call this server, delivers it, and activates it
here by its serial number. Only then does the server accept what the machine
sends. Deactivating it stops that again; what it already recorded stays.

These are called from SkulGen's own console, never from the app.
"""

import re

from django.db import transaction
from django.utils import timezone

from apps.sync.models import SyncRecord

from . import numbers, services, store
from .models import Terminal

MAX_TERMINALS = 10
#: An order SkulGen still has to act on.
OPEN = ("requested", "in_progress")
STATUS_LABELS = {
    "requested": "Ordered",
    "in_progress": "Being arranged",
    "activated": "Activated",
    "declined": "Declined",
    "cancelled": "Cancelled by the school",
}
_SERIAL = re.compile(r"^[A-Z0-9]{4,32}$")


class ActivationProblem(ValueError):
    """Something an operator typed or chose that cannot be done, in words they can act on."""


def tidy_serial(raw) -> str:
    return re.sub(r"\s+", "", raw).upper() if isinstance(raw, str) else ""


def _now() -> str:
    return timezone.now().isoformat().replace("+00:00", "Z")


def active_serials(school_id) -> list[str]:
    return list(
        SyncRecord.objects.filter(school_id=school_id, entity_type=store.TERMINAL, deleted=False)
        .order_by("entity_id")
        .values_list("entity_id", flat=True)
    )


def activate_terminal(*, school, serial: str, name: str = "", order_id: str = "") -> str:
    """Let this machine send to this school. Returns the serial as stored."""
    serial = tidy_serial(serial)
    if not _SERIAL.match(serial):
        raise ActivationProblem("The serial number is 4 to 32 letters and digits, as printed on the terminal.")
    name = " ".join((name or "").split())[:64]
    with transaction.atomic():
        order = _open_order(school.id, order_id) if order_id else None
        if order is not None and order.get("kind") == "reader":
            raise ActivationProblem("That order is for fingerprint readers, not wall terminals.")
        listed = active_serials(school.id)
        if serial not in listed and len(listed) >= MAX_TERMINALS:
            raise ActivationProblem(f"{school.name} already has {MAX_TERMINALS} terminals active.")
        terminal = Terminal.objects.select_for_update().select_related("school").filter(serial=serial).first()
        if terminal is not None and terminal.school_id != school.id:
            if serial in active_serials(terminal.school_id):
                raise ActivationProblem(
                    f"Terminal {serial} is active at {terminal.school.name}. Deactivate it there first."
                )
            # The machine has changed hands: it starts clean at its new school. Its old
            # school keeps every punch it already recorded.
            terminal.school = school
            terminal.last_seen_at = terminal.told_at = terminal.last_punch_at = None
            terminal.attlog_stamp, terminal.clock_ahead = "", False
        if terminal is None:
            terminal = Terminal(school=school, serial=serial)
        terminal.name = name
        terminal.save()

        before = store.read(school.id, store.TERMINAL, serial) or {}
        store.write(
            school.id,
            store.TERMINAL,
            serial,
            {
                "id": serial,
                "name": name,
                "activatedAt": before.get("activatedAt") or _now(),
                "orderId": order_id or before.get("orderId", ""),
            },
        )
        numbers.refresh(school.id, create=True)
        services.refresh_status(school.id)
        if order is not None:
            done = [*order.get("activatedSerials", [])]
            if serial not in done:
                done.append(serial)
            finished = len(done) >= int(order.get("quantity") or 1)
            _update_order(school.id, order, status="activated" if finished else "in_progress", activatedSerials=done)
    return serial


def activate_readers(*, school, order_id: str) -> int:
    """A fingerprint reader order delivered: the school may connect that many more
    readers (they take their places when first connected). Returns the new total."""
    from apps.fingerprints import services as fingerprints

    with transaction.atomic():
        order = _open_order(school.id, order_id)
        if order.get("kind") != "reader":
            raise ActivationProblem("That order is for wall terminals. Activate each one by its serial number.")
        quantity = int(order.get("quantity") or 1)
        try:
            allowed = fingerprints.add_readers(school, quantity)
        except fingerprints.SetupProblem as problem:
            raise ActivationProblem(str(problem)) from problem
        _update_order(school.id, order, status="activated", activatedReaders=quantity)
    return allowed


def deactivate_terminal(serial: str) -> None:
    serial = tidy_serial(serial)
    with transaction.atomic():
        terminal = Terminal.objects.filter(serial=serial).first()
        if terminal is None or serial not in active_serials(terminal.school_id):
            raise ActivationProblem(f"Terminal {serial} is not active anywhere.")
        store.remove(terminal.school_id, store.TERMINAL, serial)
        services.refresh_status(terminal.school_id)


def arrange_order(school_id, order_id: str, note: str = "") -> None:
    """SkulGen has been in touch and is arranging the order."""
    with transaction.atomic():
        order = _open_order(school_id, order_id)
        _update_order(school_id, order, status="in_progress", statusNote=_note(note))


def decline_order(school_id, order_id: str, note: str) -> None:
    note = _note(note)
    if not note:
        raise ActivationProblem("Say why the order is declined. The school sees this.")
    with transaction.atomic():
        order = _open_order(school_id, order_id)
        _update_order(school_id, order, status="declined", statusNote=note)


def _note(raw) -> str:
    return " ".join((raw or "").split())[:300]


def _open_order(school_id, order_id: str) -> dict:
    order = store.read(school_id, store.ORDER, order_id)
    if order is None:
        raise ActivationProblem("That order does not exist for this school.")
    if order.get("status") not in OPEN:
        raise ActivationProblem(f"That order is already {STATUS_LABELS.get(order.get('status'), 'closed').lower()}.")
    return order


def _update_order(school_id, order: dict, **changes) -> None:
    status_changed = changes.get("status", order.get("status")) != order.get("status")
    store.write(
        school_id,
        store.ORDER,
        order["id"],
        {**order, **changes, **({"statusChangedAt": _now()} if status_changed else {})},
    )


def orders(open_only: bool):
    """Every school's orders for the console, newest first."""
    rows = SyncRecord.objects.filter(entity_type=store.ORDER, deleted=False).select_related("school")
    rows = rows.filter(payload__status__in=OPEN) if open_only else rows.exclude(payload__status__in=OPEN)
    found = [
        {**row.payload, "school": row.school, "statusLabel": STATUS_LABELS.get(row.payload.get("status"), "")}
        for row in rows
    ]
    found.sort(key=lambda item: item.get("orderedAt") or "", reverse=True)
    return found if open_only else found[:50]


def terminals_in_use():
    """Every active terminal, with its school."""
    active = set(
        SyncRecord.objects.filter(entity_type=store.TERMINAL, deleted=False).values_list("school_id", "entity_id")
    )
    return [
        terminal
        for terminal in Terminal.objects.select_related("school").order_by("school__name", "serial")
        if (terminal.school_id, terminal.serial) in active
    ]
