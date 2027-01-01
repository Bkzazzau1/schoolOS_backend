"""Plastic student ID cards ordered from SkulGen Print (print.md 5, "Student ID cards").

The school chooses a term and classes, as for report cards: every pupil on each class's list for the term gets a
PVC card in the ID card design their section prints with, with their own QR code. What stops a card is checked
first: a pupil no longer at the school gets none, and a pupil without a passport photograph (when the design shows
one) must be given one or left out, saying why.

- The design sets whether a card has a back, so the order fills in its "sides" choice itself (the price depends on
  it), and refuses classes whose designs differ.
- When the files are made, each pupil's card is issued as not valid yet ("pending"): scanning it says so. Cards are
  drawn one side a page with 3 mm bleed (the front, then its back), a class to a file, at most ID_CARDS_AT_ONCE a
  part, in the class list's order.
- When the school says the order arrived, its cards become valid and each pupil's other cards stop being valid
  (`after_move`). Cards that will never be delivered (the order went back to draft, or was cancelled) are cancelled.

Nothing here reads a design or a pupil itself: designs registers what it knows (sources.register_id_cards).
"""

from collections.abc import Callable

from django.db import transaction

from apps.core.errors import Rejected
from apps.media.generated import store_generated

from . import files, pricing, sources
from .constants import MEDIA_CATEGORY, MEDIA_OWNER, ProductKind, State
from .models import PrintFile, PrintFileJob, PrintOrder, PrintOrderItem

#: The most cards drawn in one go, and in one part of a class's file.
ID_CARDS_AT_ONCE = 100
SIDES = "sides"


def is_id_cards(product) -> bool:
    return product.kind == ProductKind.ID_CARD


def _where(section: str) -> str:
    return f" ({section})" if section else ""


def refresh(order: PrintOrder, membership) -> None:
    """Read the classes' lists again and check each pupil's card. The caller holds the order's lock, and the order is
    a draft. Raises Rejected when no card can be issued (a design without an expiry date still to come) or the
    classes' designs differ on printing a back."""
    term, rosters = sources.report_card_roster(membership, order.term_id, [c["id"] for c in order.classes])
    plans: dict[str, sources.IdCardPlan] = {}
    for roster in rosters:
        if roster.section not in plans:
            plans[roster.section] = sources.id_card_plan(order.school, roster.section)
            problem = plans[roster.section].problem
            if problem:
                raise Rejected(f"The ID card design{_where(roster.section)}: {problem}")
    sides = {plan.sides for plan in plans.values()}
    if len(sides) > 1:
        raise Rejected("These classes' ID card designs differ: one prints a back and one does not. Order each "
                       "section's classes on their own.")
    all_ids = list(dict.fromkeys(p.student_id for roster in rosters for p in roster.pupils))
    holders = sources.id_card_holders(membership, all_ids) if all_ids else set()
    existing = {item.student_id: item for item in order.items.all()}
    seen: set[str] = set()
    position = 0
    for roster in rosters:
        photo = plans[roster.section].shows_photo
        for pupil in roster.pupils:
            if pupil.student_id in seen:
                continue
            seen.add(pupil.student_id)
            position += 1
            item = existing.get(pupil.student_id) or PrintOrderItem(order=order, student_id=pupil.student_id)
            item.class_id, item.class_name = roster.class_id, roster.class_name
            item.student_name, item.admission_number = pupil.name, pupil.admission_number
            if pupil.student_id not in holders:
                item.problems = ["not_at_school"]
            else:
                item.problems = ["missing_photo"] if photo and not pupil.has_photo else []
            item.card_id, item.position = "", position
            item.save()
    PrintOrderItem.objects.filter(order=order).exclude(student_id__in=seen).delete()
    order.term_name, order.session_name, order.term_ends_on = term.name, term.session, term.ends_on
    order.classes = [{"id": r.class_id, "name": r.class_name, "section": r.section} for r in rosters]
    if sides:
        _fill_sides(order, sides.pop())
    order.quantity = order.items.filter(left_out=False).count()
    order.save(update_fields=["term_name", "session_name", "term_ends_on", "classes", "quantity", "options",
                              "options_key", "updated_at"])


def _fill_sides(order: PrintOrder, sides: str) -> None:
    """A card's price is for its sides, which its design sets: never the school's choice."""
    spec = (order.product.options or {}).get(SIDES)
    if spec is None:
        return
    if sides not in (spec.get("choices") or {}):
        raise Rejected("SkulGen Print does not print these ID cards yet.")
    order.options = {**(order.options or {}), SIDES: sides}
    order.options_key = pricing.options_key(order.options)


class _NoLongerWanted(Exception):
    """The order changed while its files were being made: the cards issued for them are taken back."""


def _title(order: PrintOrder, name: str, number: int, parts: int) -> str:
    return f"{order.reference} {name}" + (f" part {number} of {parts}" if parts > 1 else "")


def make(order: PrintOrder, job: PrintFileJob, *, keep_alive: Callable[[], None] = lambda: None) -> None:
    """Each class's cards, issued as not valid yet and drawn for a card printer. A part already made in this round is
    not made again when the work is retried. A pupil who can no longer get a card sends the order back to draft."""
    items = list(order.items.filter(left_out=False).order_by("position"))
    sides = (order.options or {}).get(SIDES, "")
    done = set(PrintFile.objects.filter(order=order, round=job.round).values_list("class_id", "part"))
    for chosen in order.classes:
        class_items = [item for item in items if item.class_id == chosen["id"]]
        chunks = [class_items[start:start + ID_CARDS_AT_ONCE]
                  for start in range(0, len(class_items), ID_CARDS_AT_ONCE)]
        for number, chunk in enumerate(chunks, start=1):
            if (chosen["id"], number) in done:
                continue
            try:
                _make_part(order, job, chosen, chunk, number, len(chunks), sides)
            except _NoLongerWanted:
                return
            except Rejected as error:
                files._give_back(job, f"{chosen['name']}: {error} Check the order again.")
                return
            keep_alive()
    files.finish(order, job)


def _make_part(order, job, chosen, chunk, number, parts, sides) -> None:
    title = _title(order, chosen["name"], number, parts)
    # One transaction: the cards issued here are kept only with the file that prints them.
    with transaction.atomic():
        made = sources.make_id_cards(order.submitted_by, [item.student_id for item in chunk], sides=sides)
        data, pages = files.join([made.pdf], title)
        locked = PrintOrder.objects.select_for_update().get(id=order.id)
        if files._stale(locked, job):
            raise _NoLongerWanted
        asset = store_generated(
            locked.school, owner_type=MEDIA_OWNER, owner_id=str(locked.id), category=MEDIA_CATEGORY,
            file_name=f"{title}.pdf", data=data, mime_type="application/pdf", made_for=locked.submitted_by,
        )
        PrintFile.objects.create(
            order=locked, round=job.round, class_id=chosen["id"], class_name=chosen["name"], part=number,
            parts=parts, copies=len(chunk), pages=pages, asset=asset, sha256=asset.checksum_sha256,
            byte_size=asset.byte_size,
        )
        for item in chunk:
            document_id, version = made.documents[item.student_id]
            item.issued_document_id, item.card_version = document_id, version
            item.save(update_fields=["issued_document_id", "card_version"])


def _cards(order: PrintOrder, *, printed_only: bool) -> list[PrintOrderItem]:
    items = order.items.exclude(issued_document_id="")
    return list(items.filter(left_out=False) if printed_only else items)


def after_move(order: PrintOrder, to_state: str) -> None:
    """Delivered: the printed cards become valid. Back to draft or cancelled: they will never be handed out, so they
    are cancelled, and the pupils' own cards stay as they were. Called by states.move, in its transaction."""
    if to_state == State.DELIVERED:
        sources.activate_id_cards(order.school, [item.issued_document_id for item in _cards(order, printed_only=True)])
    elif to_state in (State.DRAFT, State.CANCELLED):
        items = _cards(order, printed_only=False)
        sources.cancel_id_cards(order.school, [item.issued_document_id for item in items])
        PrintOrderItem.objects.filter(id__in=[item.id for item in items]).update(issued_document_id="",
                                                                                card_version=None)


#: A card's status while its order is open, and once it was delivered.
CURRENT = frozenset({"pending", "valid"})


def job_lines(order: PrintOrder) -> list[str]:
    """What the printer's job sheet says of plastic ID cards."""
    two = (order.options or {}).get(SIDES) == "two"
    return [
        "Size: CR80 PVC cards, 85.6 x 53.98 mm (the bank-card size), 0.76 mm thick",
        "Files: one side a page, with 3 mm of bleed on every edge. Trim to the card",
        "Both sides: each card's front, then its back" if two else "One side: the front only",
        "Each card has its own QR code: print every page once, in the files' order, and keep each class together",
    ]
