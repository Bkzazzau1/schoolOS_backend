"""Where the documents' contents come from, without designs importing the features that own them.

A school's designs say how a document looks; its contents (a pupil's results, their passport photograph) belong to
other features. Each of those features registers a source here from its own `AppConfig.ready()`, the way features
register owner kinds with apps/media/registry.py. Designs never computes or accepts a result itself: it prints what
the source gives it.

A report card source answers one question: "the report card with this id, as this person may see it, or None".
It decides visibility by the feature's own rules, so a card someone may not open on screen cannot be printed either.
"""

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class SubjectLine:
    subject: str
    #: The total as a percentage; None when nothing was recorded.
    percent: float | None
    grade: str
    #: The parts of the total, when the card was compiled with them (apps/report_cards/breakdown.py).
    ca_score: float | None = None
    ca_maximum: float | None = None
    exam_score: float | None = None
    exam_maximum: float | None = None

    @property
    def has_parts(self) -> bool:
        return self.ca_score is not None or self.exam_score is not None


@dataclass(frozen=True)
class ReportCardData:
    id: str
    #: draft, submitted, reviewed or released.
    state: str
    #: The card's own version: it goes up each time the card changes.
    version: int
    student_name: str
    student_code: str
    admission_number: str
    class_name: str
    #: The class's stage, e.g. "Primary" (a section's name or stage).
    section: str
    term: str
    session: str
    subjects: tuple[SubjectLine, ...]
    overall_average: float | None
    overall_grade: str
    class_position: int | None
    class_size: int | None
    attendance_percent: int | None
    class_teacher_comment: str
    principal_comment: str
    #: ISO time, when released.
    released_at: str | None
    #: (grade, lowest percent) from the best grade down, e.g. (("A", 70), ..., ("F", 0)).
    grading_key: tuple[tuple[str, float], ...] = ()
    #: The pupil's passport photograph (PNG or JPEG), when there is one and this person may see it.
    passport: bytes | None = field(default=None, repr=False)

    @property
    def released(self) -> bool:
        return self.state == "released"


#: (membership, report card id) -> the card as this membership may see it, or None.
ReportCardReader = Callable[[object, str], ReportCardData | None]

_report_card_reader: list[ReportCardReader] = []


def register_report_card_reader(reader: ReportCardReader) -> None:
    if _report_card_reader:
        raise ValueError("A report card reader is already registered.")
    _report_card_reader.append(reader)


def report_card(membership, card_id: str) -> ReportCardData | None:
    if not _report_card_reader:
        return None
    return _report_card_reader[0](membership, card_id)


def report_card_reopened(school, card_id: str) -> int:
    """The report cards feature calls this, in its own transaction, when it takes a released card back for
    correction: every copy issued of the card stops being current at once (the QR check says "replaced"), before any
    corrected copy exists. Returns how many copies changed."""
    from .issuing import replace_issued_report_card

    return replace_issued_report_card(school, card_id)


# -- exam sheets: a class's pupils ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class SheetPupil:
    name: str
    admission_number: str


@dataclass(frozen=True)
class SheetRoster:
    """A class's pupils for a term, for named exam sheets: only pupils still on the class's roster that term (a
    pupil who has left gets none), in the order the class list shows them."""
    term_name: str
    session_name: str
    class_name: str
    #: The class's stage ("Primary"), which picks the design its sheets print with.
    section: str
    pupils: tuple[SheetPupil, ...]


#: (membership, term id, class id) -> the class's roster for the term. Raises Rejected for a term or class that does
#: not exist, or whose pupils this membership may not print.
SheetRosterReader = Callable[[object, str, str], SheetRoster]

_sheet_roster: list[SheetRosterReader] = []


def register_sheet_roster(reader: SheetRosterReader) -> None:
    if _sheet_roster:
        raise ValueError("A sheet roster reader is already registered.")
    _sheet_roster.append(reader)


def sheet_roster(membership, term_id: str, class_id: str) -> SheetRoster:
    if not _sheet_roster:
        from apps.core.errors import Rejected

        raise Rejected("Named sheets cannot be made on this server.")
    return _sheet_roster[0](membership, term_id, class_id)


# -- student ID cards: the pupils ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class IdCardPupil:
    """What a pupil's ID card shows, and nothing more: never their health, family, fees, date of birth or address."""
    #: The pupil's own id on the server (what an issued card is a copy of).
    student_id: str
    name: str
    class_name: str
    #: The class's stage ("Primary"), which picks the design the card prints with.
    section: str
    admission_number: str
    student_code: str
    #: The pupil's passport photograph (PNG or JPEG), when there is one and this person may see it.
    passport: bytes | None = field(default=None, repr=False)


#: (membership, registration ids, student ids) -> the pupils, in the order asked for. Only pupils at the school now,
#: whom this membership may see. Raises Rejected naming any it cannot give.
IdCardReader = Callable[..., list[IdCardPupil]]

#: (membership, student ids) -> which of them can get a card now (the check before a plastic card order).
IdCardHolders = Callable[[object, list[str]], set[str]]

_id_card_reader: list[IdCardReader] = []
_id_card_holders: list[IdCardHolders] = []


def register_id_card_reader(reader: IdCardReader, *, holders: IdCardHolders) -> None:
    if _id_card_reader:
        raise ValueError("An ID card reader is already registered.")
    _id_card_reader.append(reader)
    _id_card_holders.append(holders)


def id_card_pupils(membership, *, registration_ids=(), student_ids=()) -> list[IdCardPupil]:
    if not _id_card_reader:
        from apps.core.errors import Rejected

        raise Rejected("ID cards cannot be made on this server.")
    return _id_card_reader[0](membership, registration_ids=tuple(registration_ids), student_ids=tuple(student_ids))


def id_card_holders(membership, student_ids) -> set[str]:
    if not _id_card_holders:
        return set()
    return _id_card_holders[0](membership, list(student_ids))
