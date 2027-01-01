"""The check before ordering (print.md 4.2).

For the order's term and classes: every pupil on each class's roster and whatever stops their card printing - no
released card, a subject with no score, a missing comment, or no photograph when the design shows one. Each is fixed
(and the check run again) or the pupil is left out on purpose; that choice, who made it and why stay on the order.
A pupil who has left the class leaves the order when it is checked again, and one who joined is added.
"""

from . import sheet_orders, sources
from .constants import ProductKind
from .models import PrintOrder, PrintOrderItem


def problems_of(pupil: sources.Pupil, shows_photo: bool) -> list[str]:
    if not pupil.card_id:
        return ["no_released_card"]
    found = []
    if not pupil.released:
        found.append("no_released_card")
    if pupil.missing_scores:
        found.append("missing_scores")
    if pupil.missing_comments:
        found.append("missing_comments")
    if shows_photo and not pupil.has_photo:
        found.append("missing_photo")
    return found


def refresh(order: PrintOrder, membership) -> None:
    """Read the rosters again and bring the order's pupils up to date. The caller holds the order's lock, and the
    order is a draft. An exam sheet order has its own check (sheet_orders.py): nothing of a report card stops a
    sheet printing. A reprint keeps only the pupils chosen for it (reprints.py)."""
    _refresh(order, membership)
    if order.reprint_of_id is not None:
        from . import reprints  # here, not at the top: reprints reads this module

        reprints.limit(order)


def _refresh(order: PrintOrder, membership) -> None:
    if order.sheet_kind:
        sheet_orders.refresh(order, membership)
        return
    if order.product.kind == ProductKind.ID_CARD:
        from . import id_card_orders  # here, not at the top: it makes files with files.py, which reads this module

        id_card_orders.refresh(order, membership)
        return
    term, rosters = sources.report_card_roster(membership, order.term_id, [c["id"] for c in order.classes])
    existing = {item.student_id: item for item in order.items.all()}
    seen: set[str] = set()
    position = 0
    for roster in rosters:
        photo = sources.shows_photo(order.school, roster.section)
        for pupil in roster.pupils:
            if pupil.student_id in seen:
                continue
            seen.add(pupil.student_id)
            position += 1
            item = existing.get(pupil.student_id) or PrintOrderItem(order=order, student_id=pupil.student_id)
            item.class_id, item.class_name = roster.class_id, roster.class_name
            item.student_name, item.admission_number = pupil.name, pupil.admission_number
            item.card_id = pupil.card_id
            item.problems = problems_of(pupil, photo)
            item.position = position
            item.save()
    PrintOrderItem.objects.filter(order=order).exclude(student_id__in=seen).delete()
    order.term_name, order.session_name, order.term_ends_on = term.name, term.session, term.ends_on
    order.classes = [{"id": r.class_id, "name": r.class_name} for r in rosters]
    order.quantity = printed(order).count()
    order.save(update_fields=["term_name", "session_name", "term_ends_on", "classes", "quantity", "updated_at"])


def printed(order: PrintOrder):
    return order.items.filter(left_out=False)


def count(order: PrintOrder) -> int:
    """How many are printed: the cards of the pupils not left out, or the order's sheets."""
    return sheet_orders.quantity(order) if order.sheet_kind else printed(order).count()


def unresolved(order: PrintOrder) -> list[PrintOrderItem]:
    """Pupils still in the order whose card cannot print as it is."""
    return [item for item in printed(order) if item.problems]
