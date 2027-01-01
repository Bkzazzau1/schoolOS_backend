"""What orders need from other features, without importing them (the way apps/designs/sources.py works).

- The report cards feature registers a roster reader: for a term and some classes, every pupil on each class's roster
  with the facts the check before ordering needs (print.md 4.2). It decides who may see which class, by its own rules.
- The designs feature registers what it knows of printed copies: issuing a released card's frozen copy (the PDF the
  printer gets), whether a copy is still current, and whether a section's design shows a photograph.
- It also registers exam sheets (print.md 5): how many pages a copy has in a section's design, drawing a file of
  copies, giving out booklet numbers (they are the school's, shared with its downloads), and the labels for packs.
- And plastic ID cards: what a section's ID card design needs (a photograph, a back, an expiry date still to come),
  which pupils can get a card now, issuing and drawing cards not valid yet, and making them valid once delivered (or
  cancelling them when they never will be).

Both register from their own `AppConfig.ready()`. Orders never compute or accept a result themselves.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable


@dataclass(frozen=True)
class Pupil:
    student_id: str
    name: str
    admission_number: str
    #: Their report card for the term ("" when they have none) and its state.
    card_id: str
    card_state: str
    #: A subject with no score, or no subjects at all.
    missing_scores: bool
    #: The class teacher's or the head's comment is empty.
    missing_comments: bool
    has_photo: bool

    @property
    def released(self) -> bool:
        return self.card_state == "released"


@dataclass(frozen=True)
class ClassRoster:
    class_id: str
    class_name: str
    #: The class's stage ("Primary"), which picks the design its cards print with.
    section: str
    pupils: tuple[Pupil, ...]
    #: The class's subjects that session, by name (for exam sheets ordered one set a subject).
    subjects: tuple[str, ...] = ()


@dataclass(frozen=True)
class Term:
    id: str
    name: str
    session: str
    #: The day the term ends, when the school has set it.
    ends_on: date | None = None


@dataclass(frozen=True)
class IssuedCopy:
    #: The frozen copy's id (an IssuedDocument) and the card's version in it.
    id: str
    card_version: int
    pdf: bytes


@dataclass(frozen=True)
class SheetCopy:
    """One copy of an exam sheet in an order's file: for a pupil, or blank (no name)."""
    name: str = ""
    admission_number: str = ""
    class_name: str = ""
    #: Printed in the subject box ("" leaves it for the pupil to fill in).
    subject: str = ""
    #: The booklet number as printed ("" when it has none).
    serial: str = ""


@dataclass(frozen=True)
class IdCardPlan:
    """What a section's ID card design needs of each card."""
    shows_photo: bool
    #: "two" when the card has a back, else "one": what the order is priced by.
    sides: str
    #: Why no card can be issued with it now ("" when they can), as a sentence.
    problem: str = ""


@dataclass(frozen=True)
class IdCardFile:
    pdf: bytes
    #: {student id: (the issued card's id, its version)}.
    documents: dict
    without_photo: int = 0


#: (membership, term id, class ids) -> the term and each class's roster, in the order asked. Raises Rejected for a
#: term or class this membership may not order for (or that does not exist).
RosterReader = Callable[[object, str, list[str]], tuple[Term, list[ClassRoster]]]
#: (membership, class ids) -> whether this membership sees every report card of all of them. An order whose classes
#: someone may not see is not shown to them at all.
ClassCheck = Callable[[object, list[str]], bool]
#: (membership, report card id) -> the card's current frozen copy, issued now if need be; None when it is not
#: released or this membership may not see it.
Issuer = Callable[[object, str], IssuedCopy | None]
#: (school, copy ids) -> {copy id: "valid" | "replaced" | "cancelled"}.
CopyStatuses = Callable[[object, list[str]], dict[str, str]]
#: (school, section) -> whether that section's report card design shows the pupil's photograph.
ShowsPhoto = Callable[[object, str], bool]

#: (school, product, section) -> the pages of one copy, in the design that section prints with.
SheetPages = Callable[[object, str, str], int]
#: (school, product, section, copies, *, term, extra) -> the PDF of these copies, one after another.
SheetDrawer = Callable[..., bytes]
#: (school, count, *, membership, reference, term_id) -> the first of `count` new booklet numbers, which run on.
SerialAllocator = Callable[..., int]
#: (number) -> the booklet number as it is printed.
SerialText = Callable[[int], str]
#: (school, packs) -> a PDF of labels, one for each pack: [{"title", "lines", "first", "last", "count"}].
PackLabels = Callable[[object, list[dict]], bytes]

_roster: list[RosterReader] = []
_class_check: list[ClassCheck] = []
_designs: dict[str, Callable] = {}
_sheets: dict[str, Callable] = {}
_id_cards: dict[str, Callable] = {}


def register_report_card_roster(reader: RosterReader, sees_classes: ClassCheck) -> None:
    if _roster:
        raise ValueError("A report card roster is already registered.")
    _roster.append(reader)
    _class_check.append(sees_classes)


def register_designs(*, issue: Issuer, copy_statuses: CopyStatuses, shows_photo: ShowsPhoto) -> None:
    if _designs:
        raise ValueError("Designs are already registered.")
    _designs.update(issue=issue, copy_statuses=copy_statuses, shows_photo=shows_photo)


def register_exam_sheets(*, pages: SheetPages, draw: SheetDrawer, allocate: SerialAllocator,
                         serial_text: SerialText, labels: PackLabels) -> None:
    if _sheets:
        raise ValueError("Exam sheets are already registered.")
    _sheets.update(pages=pages, draw=draw, allocate=allocate, serial_text=serial_text, labels=labels)


def register_id_cards(*, plan: Callable[[object, str], IdCardPlan], holders: Callable[[object, list[str]], set[str]],
                      make: Callable[..., IdCardFile], activate: Callable[[object, list[str]], int],
                      cancel: Callable[[object, list[str]], int]) -> None:
    """plan(school, section); holders(membership, student ids); make(membership, student ids, *, sides);
    activate(school, card ids) and cancel(school, card ids)."""
    if _id_cards:
        raise ValueError("ID cards are already registered.")
    _id_cards.update(plan=plan, holders=holders, make=make, activate=activate, cancel=cancel)


def _need(found, what):
    if not found:
        raise RuntimeError(f"SkulGen Print needs {what}, and nothing registered it.")
    return found


def report_card_roster(membership, term_id: str, class_ids: list[str]) -> tuple[Term, list[ClassRoster]]:
    return _need(_roster, "a report card roster")[0](membership, term_id, class_ids)


def sees_classes(membership, class_ids: list[str]) -> bool:
    return _need(_class_check, "a report card roster")[0](membership, class_ids)


def issue(membership, card_id: str) -> IssuedCopy | None:
    return _need(_designs, "designs")["issue"](membership, card_id)


def copy_statuses(school, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    return _need(_designs, "designs")["copy_statuses"](school, ids)


def shows_photo(school, section: str) -> bool:
    return _need(_designs, "designs")["shows_photo"](school, section)


def sheet_pages(school, product: str, section: str) -> int:
    return _need(_sheets, "exam sheets")["pages"](school, product, section)


def draw_sheets(school, product: str, section: str, copies: list[SheetCopy], *, term: str = "",
                extra: bool = False) -> bytes:
    return _need(_sheets, "exam sheets")["draw"](school, product, section, copies, term=term, extra=extra)


def allocate_serials(school, count: int, *, membership, reference: str, term_id: str = "") -> int:
    return _need(_sheets, "exam sheets")["allocate"](school, count, membership=membership, reference=reference,
                                                     term_id=term_id)


def serial_text(number: int) -> str:
    return _need(_sheets, "exam sheets")["serial_text"](number)


def pack_labels(school, packs: list[dict]) -> bytes:
    return _need(_sheets, "exam sheets")["labels"](school, packs)


def id_card_plan(school, section: str) -> IdCardPlan:
    return _need(_id_cards, "ID cards")["plan"](school, section)


def id_card_holders(membership, student_ids: list[str]) -> set[str]:
    return _need(_id_cards, "ID cards")["holders"](membership, student_ids)


def make_id_cards(membership, student_ids: list[str], *, sides: str) -> IdCardFile:
    return _need(_id_cards, "ID cards")["make"](membership, student_ids, sides=sides)


def activate_id_cards(school, ids: list[str]) -> int:
    return _need(_id_cards, "ID cards")["activate"](school, ids) if ids else 0


def cancel_id_cards(school, ids: list[str]) -> int:
    return _need(_id_cards, "ID cards")["cancel"](school, ids) if ids else 0
