"""What SkulGen Print orders get from designs (apps/printing/sources.py), registered from DesignsConfig.ready().

An order prints the very copies the QR codes check: each released card's issued copy (issuing.issue), made now only
if it was never made for the card's current version, design and look.

An order of exam sheets (print.md 5) is drawn here in the design its section prints with, like a download
(sheets.py), and its booklets are numbered from the same run as the school's downloads (serials.py), so no two
booklets of a school ever share a number.

An order of plastic ID cards is issued and drawn here too (id_cards.py): each pupil's card as not valid yet until the
order is delivered, one side a page with bleed for a card printer.
"""

import uuid

from django.utils import timezone

from apps.core.errors import Rejected
from apps.printing.sources import IdCardFile, IdCardPlan, IssuedCopy, SheetCopy

from . import (
    id_card_format, id_cards, issuing, look as school_look, pdf, serials, sheet_html, sheet_labels, sheets, sources,
)
from .models import IssuedDocument, SerialBatch


class CannotMakePdfs(RuntimeError):
    """This server cannot make PDFs just now; the print worker tries again later."""

    code = "pdf_unavailable"


def issue(membership, card_id: str) -> IssuedCopy | None:
    card = sources.report_card(membership, card_id)
    if card is None or not card.released:
        return None
    if not pdf.available():
        raise CannotMakePdfs("PDFs cannot be made on this server just now.")
    document, data = issuing.issue(membership, card)
    return IssuedCopy(id=str(document.id), card_version=document.subject_version, pdf=data)


def copy_statuses(school, ids: list[str]) -> dict[str, str]:
    wanted = []
    for value in ids:
        try:
            wanted.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    rows = IssuedDocument.objects.filter(school=school, id__in=wanted).values_list("id", "status")
    return {str(found): status for found, status in rows}


def shows_photo(school, section: str) -> bool:
    design, _version = issuing.design_for(school, section)
    return bool(design["settings"]["show"]["photo"])


# -- exam sheets -------------------------------------------------------------------------------------------------


def _ready() -> None:
    if not pdf.available():
        raise CannotMakePdfs("PDFs cannot be made on this server just now.")


def sheet_pages(school, product: str, section: str) -> int:
    design, _version = issuing.design_for(school, section, product)
    return sheet_html.pages_per_copy(design, sheet_html.Fill())


def draw_sheets(school, product: str, section: str, copies: list[SheetCopy], *, term: str = "",
                extra: bool = False) -> bytes:
    _ready()
    design, _version = issuing.design_for(school, section, product)
    fill = sheet_html.Fill(term=term, extra=extra)
    drawn = [
        sheet_html.Copy(
            pupil=sheet_html.Pupil(name=c.name, admission_number=c.admission_number, class_name=c.class_name)
            if c.name else None,
            serial=c.serial, subject=c.subject,
        )
        for c in copies
    ]
    return sheets.draw(design, school_look.school_look(school, design), drawn or [sheet_html.Copy()], fill)


def allocate_serials(school, count: int, *, membership, reference: str, term_id: str = "") -> int:
    numbers = serials.allocate(school, "answer_booklet", count, purpose=SerialBatch.Purpose.ORDER,
                               membership=membership, reference=reference, term_id=term_id)
    return int(numbers[0])


def pack_labels(school, packs: list[dict]) -> bytes:
    _ready()
    design, _version = issuing.design_for(school, "", "answer_booklet")
    return pdf.html_to_pdf(sheet_labels.build(school_look.school_look(school, design), packs))


# -- plastic ID cards ----------------------------------------------------------------------------------------------


def id_card_plan(school, section: str) -> IdCardPlan:
    design, _version = issuing.design_for(school, section, id_cards.KIND)
    settings = design["settings"]
    return IdCardPlan(
        shows_photo=bool(settings["photo"]), sides="two" if settings["back"]["show"] else "one",
        problem=id_card_format.expiry_problem(settings["expiresOn"], timezone.localdate()) or "",
    )


def id_card_holders(membership, student_ids: list[str]) -> set[str]:
    return sources.id_card_holders(membership, student_ids)


def make_id_cards(membership, student_ids: list[str], *, sides: str) -> IdCardFile:
    """These pupils' cards, issued as not valid yet, one side a page with bleed, in the order given. Refused when a
    pupil's design no longer prints the sides the order was priced for."""
    _ready()
    pupils = sources.id_card_pupils(membership, student_ids=student_ids)
    for section in dict.fromkeys(pupil.section for pupil in pupils):
        if id_card_plan(membership.school, section).sides != sides:
            now = "prints a back" if sides == "one" else "prints no back"
            raise Rejected(f"The ID card design for {section or 'the school'} now {now}, unlike when the order was "
                           "checked.")
    made = id_cards.make(membership, pupils, layout="single", pending=True)
    return IdCardFile(
        pdf=made.data, without_photo=made.without_photo,
        documents={d.subject_id: (str(d.id), d.subject_version) for d in made.documents},
    )


def activate_id_cards(school, document_ids: list[str]) -> int:
    return id_cards.activate(school, _uuids(document_ids))


def cancel_id_cards(school, document_ids: list[str]) -> int:
    return id_cards.cancel_pending(school, _uuids(document_ids))


def _uuids(values) -> list:
    found = []
    for value in values:
        try:
            found.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return found
