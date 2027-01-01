"""Exam sheets ordered from SkulGen Print (print.md 5, step 10): answer booklets, answer sheets (and extra sheets),
objective sheets and graph sheets, in the school's own designs.

- blank: a quantity the school chooses, in the design of the section it names (or the school's own). Every booklet
  still gets its own number when the files are made. Extra sheets (from the answer sheet's design) are blank too.
- named: one set for each pupil on the rosters of the classes chosen, for the term: their name, admission number and
  class printed from the roster, sorted by class in class-list order. A pupil who has left the class is not on the
  roster, so gets none; a pupil can also be left out on purpose, saying why, as on a report card order. With
  `perSubject`, one set for each of the class's subjects, with the subject printed on it.

The quantity is the server's: what a blank order asks for, or what the rosters give. A booklet's price depends on its
pages, which its design sets, so the order fills in its "pages" choice itself.

`suggestion` is the quantity the school might order: pupils x subjects x sheets each, plus a spare percentage
(settings.PRINT_SHEET_SPARE_PERCENT; a placeholder until SkulGen sets it, print.md 13). The school can change it.
"""

from django.conf import settings

from apps.core.errors import Rejected
from apps.core.validation import text

from . import pricing, sources
from .constants import (
    BOOKLET, MAX_CLASSES, MAX_SHEET_COPIES, MAX_SHEET_QUANTITY, SHEET_BLANK, SHEET_EXTRA, SHEET_KINDS, SHEET_NAMED,
    SHEET_SPARE_PERCENT, ProductKind,
)
from .models import PrintFile, PrintOrder, PrintOrderItem, PrintProduct

MAX_SHEETS_EACH = 10


def is_sheets(product: PrintProduct) -> bool:
    return product.kind == ProductKind.EXAM_SHEET


def _flag(body, key: str, default: bool) -> bool:
    if key not in body:
        return default
    if not isinstance(body[key], bool):
        raise Rejected(f"{key} must be true or false.")
    return body[key]


def _whole(body, key: str, low: int, high: int, default: int | None = None) -> int:
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Rejected(f"{key} must be a whole number from {low} to {high}.")
    return value


def class_ids(body) -> list[str]:
    value = body.get("classIds")
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise Rejected("classIds must be a list of class ids.")
    unique = list(dict.fromkeys(v.strip() for v in value))
    if not unique:
        raise Rejected("Choose at least one class.")
    if len(unique) > MAX_CLASSES:
        raise Rejected(f"An order can have at most {MAX_CLASSES} classes.")
    return unique


def _kind(body, product: PrintProduct) -> str:
    kind = body.get("sheetKind")
    if kind not in SHEET_KINDS:
        raise Rejected("sheetKind is blank, named or extra.")
    if kind == SHEET_EXTRA and product.code != "answer_sheet":
        raise Rejected("Extra sheets come from the answer sheet's design: order answer sheets.")
    return kind


def fields(body: dict, product: PrintProduct) -> dict:
    """The order's exam sheet fields, from a new order's body."""
    kind = _kind(body, product)
    found = {
        "sheet_kind": kind,
        "sheet_subject": text(body, "subject", max_len=60, required=False),
        "sheet_per_subject": False, "sheet_copies": 1, "sheet_section": "", "term_id": "", "classes": [],
    }
    if kind == SHEET_NAMED:
        found.update(
            term_id=text(body, "termId", max_len=128),
            classes=[{"id": class_id, "name": ""} for class_id in class_ids(body)],
            sheet_per_subject=_flag(body, "perSubject", False),
            sheet_copies=_whole(body, "copies", 1, MAX_SHEET_COPIES, default=1),
        )
        if found["sheet_per_subject"]:
            found["sheet_subject"] = ""
    else:
        found.update(
            sheet_section=text(body, "section", max_len=60, required=False),
            quantity=_whole(body, "quantity", 1, MAX_SHEET_QUANTITY),
        )
    return found


def change(order: PrintOrder, body: dict) -> None:
    """Change a draft's sheet choices (what `fields` reads, less the kind and the term)."""
    if "subject" in body:
        order.sheet_subject = text(body, "subject", max_len=60, required=False)
    if order.sheet_kind == SHEET_NAMED:
        if "classIds" in body:
            order.classes = [{"id": class_id, "name": ""} for class_id in class_ids(body)]
        order.sheet_per_subject = _flag(body, "perSubject", order.sheet_per_subject)
        if "copies" in body:
            order.sheet_copies = _whole(body, "copies", 1, MAX_SHEET_COPIES)
        if order.sheet_per_subject:
            order.sheet_subject = ""
    else:
        if "section" in body:
            order.sheet_section = text(body, "section", max_len=60, required=False)
        if "quantity" in body:
            order.quantity = _whole(body, "quantity", 1, MAX_SHEET_QUANTITY)


def sets_of(order: PrintOrder, class_id: str) -> int:
    """How many sets each pupil of this class gets."""
    if not order.sheet_per_subject:
        return order.sheet_copies
    chosen = next((c for c in order.classes if c["id"] == class_id), {})
    return len(chosen.get("subjects") or ()) * order.sheet_copies


def quantity(order: PrintOrder) -> int:
    if order.sheet_kind != SHEET_NAMED:
        return order.quantity
    return sum(sets_of(order, item.class_id) for item in order.items.filter(left_out=False))


def refresh(order: PrintOrder, membership) -> None:
    """Read the rosters again (a named order), the booklet's pages from its design, and count the order. The caller
    holds the order's lock, and the order is a draft."""
    sections = {order.sheet_section}
    if order.sheet_kind == SHEET_NAMED:
        sections = _read_rosters(order, membership)
    _fill_pages(order, sections)
    order.quantity = quantity(order)
    order.save(update_fields=["term_name", "session_name", "term_ends_on", "classes", "quantity", "options",
                              "options_key", "sheet_subject", "updated_at"])


def _read_rosters(order: PrintOrder, membership) -> set[str]:
    term, rosters = sources.report_card_roster(membership, order.term_id, [c["id"] for c in order.classes])
    if order.sheet_per_subject:
        bare = [r.class_name for r in rosters if not r.subjects]
        if bare:
            raise Rejected(f"{bare[0]} has no subjects this session, so there is nothing to print one set a subject "
                           "for. Add its subjects, or order one set each.")
    existing = {item.student_id: item for item in order.items.all()}
    seen: set[str] = set()
    position = 0
    for roster in rosters:
        for pupil in roster.pupils:
            if pupil.student_id in seen:
                continue
            seen.add(pupil.student_id)
            position += 1
            item = existing.get(pupil.student_id) or PrintOrderItem(order=order, student_id=pupil.student_id)
            item.class_id, item.class_name = roster.class_id, roster.class_name
            item.student_name, item.admission_number = pupil.name, pupil.admission_number
            # Nothing of a report card stops a sheet printing.
            item.card_id, item.problems, item.position = "", [], position
            item.save()
    PrintOrderItem.objects.filter(order=order).exclude(student_id__in=seen).delete()
    order.term_name, order.session_name, order.term_ends_on = term.name, term.session, term.ends_on
    order.classes = [
        {"id": r.class_id, "name": r.class_name, "section": r.section,
         "subjects": list(r.subjects) if order.sheet_per_subject else []}
        for r in rosters
    ]
    return {r.section for r in rosters}


def _fill_pages(order: PrintOrder, sections: set[str]) -> None:
    """A booklet's price is for its pages, which its design sets: never the school's choice."""
    spec = (order.product.options or {}).get("pages")
    if spec is None:
        return
    counts = sorted({sources.sheet_pages(order.school, order.product.code, section) for section in sections})
    if len(counts) > 1:
        raise Rejected(f"These classes' answer booklet designs have different pages ({' and '.join(map(str, counts))}). "
                       "Order each section's classes on their own.")
    pages = str(counts[0])
    if pages not in (spec.get("choices") or {}):
        raise Rejected(f"SkulGen Print does not print booklets of {pages} pages yet.")
    order.options = {**(order.options or {}), "pages": pages}
    order.options_key = pricing.options_key(order.options)


def spare_percent() -> int:
    return max(0, min(100, int(getattr(settings, "PRINT_SHEET_SPARE_PERCENT", SHEET_SPARE_PERCENT))))


def suggestion(membership, term_id: str, chosen: list[str], sheets_each: int) -> dict:
    """What the school might order for these classes: each pupil's sheets for each subject, and a spare."""
    if not 1 <= sheets_each <= MAX_SHEETS_EACH:
        raise Rejected(f"sheetsEach must be a whole number from 1 to {MAX_SHEETS_EACH}.")
    term, rosters = sources.report_card_roster(membership, term_id, chosen)
    classes, base = [], 0
    for roster in rosters:
        subjects = len(roster.subjects)
        base += len(roster.pupils) * max(subjects, 1) * sheets_each
        classes.append({"id": roster.class_id, "name": roster.class_name, "pupils": len(roster.pupils),
                        "subjects": subjects})
    percent = spare_percent()
    spare = -(-base * percent // 100)
    return {
        "term": {"id": term.id, "name": term.name, "session": term.session}, "classes": classes,
        "pupils": sum(c["pupils"] for c in classes), "sheetsEach": sheets_each, "sparePercent": percent,
        "spare": spare, "quantity": min(base + spare, MAX_SHEET_QUANTITY),
        # The spare percentage is not SkulGen's final figure yet (print.md 13).
        "placeholder": not hasattr(settings, "PRINT_SHEET_SPARE_PERCENT"),
    }


def pages_each(order: PrintOrder) -> int | None:
    """The pages of one copy, from the files made (the design may have changed since)."""
    made = PrintFile.objects.filter(order=order, round=order.files_round, contents="print").exclude(copies=0).first()
    return made.pages // made.copies if made else None


def job_lines(order: PrintOrder, pages_each: int | None) -> list[str]:
    """What the printer's job sheet says of an exam sheet order: size, paper, binding and pages (print.md 5)."""
    code = order.product.code
    lines = ["Size: A4, plain white paper"]
    if pages_each:
        lines.append(f"Pages each: {pages_each}")
    if code == BOOKLET:
        lines.append("Binding: folded and stapled on the fold, pages in reading order")
        if order.serial_first is not None:
            first, last = sources.serial_text(order.serial_first), sources.serial_text(order.serial_last)
            lines.append(f"Booklet numbers {first} to {last}: keep the files' order, one label for each pack")
    elif code == "answer_sheet":
        lines.append("One leaf, printed on both sides")
    else:
        lines.append("One side of each leaf")
    if order.sheet_kind == SHEET_NAMED:
        lines.append("Named: keep each class's sheets together, in the files' order")
    elif code != BOOKLET:
        lines.append(f"Blank: print the file {order.quantity} times")
    return lines


def describe(order: PrintOrder) -> dict | None:
    """The order's sheet choices, as the app sees them."""
    if not order.sheet_kind:
        return None
    return {
        "kind": order.sheet_kind, "section": order.sheet_section, "subject": order.sheet_subject,
        "perSubject": order.sheet_per_subject, "copies": order.sheet_copies,
        "firstNumber": sources.serial_text(order.serial_first) if order.serial_first is not None else "",
        "lastNumber": sources.serial_text(order.serial_last) if order.serial_last is not None else "",
    }


def blank_name(order: PrintOrder) -> str:
    if order.sheet_kind == SHEET_EXTRA:
        return "Extra sheets"
    return f"Blank {order.product.name.lower()}" if order.sheet_kind == SHEET_BLANK else order.product.name
