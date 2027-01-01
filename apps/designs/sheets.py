"""Exam sheets as PDFs (print.md 5): blank ones for the school to photocopy, and named class sets.

- blank: one copy of the sheet with nothing of any pupil on it, for the school to photocopy. A blank booklet's number
  box is left empty.
- named: a copy for every pupil on the class's roster that term (or two or three each), in class-list order, with
  the pupil's name, admission number, class and term already printed. A pupil who has left is not on the roster and
  gets none. Each named answer booklet gets the next booklet number of the school (serials.py).
- extra: a blank extra sheet (from the answer sheet's design) for a pupil who fills their booklet, with boxes for
  their name, admission number and booklet number.

The design is the one the class's section prints with (or the section asked for, for blank sheets): its section's
own published design, else the school's, else the classic template.
"""

import dataclasses
from dataclasses import dataclass

from apps.core.errors import Rejected

from . import issuing, look as school_look, pdf, serials, sheet_html, sources, stamp
from .format import clean_text
from .models import SerialBatch
from .sheet_format import MAX_QUESTIONS, SHEET_PRODUCTS

KINDS = ("blank", "named", "extra")
#: At most this many pages in one download, so a download is made while the person waits.
MAX_PAGES = 1200
MAX_COPIES = 3


@dataclass(frozen=True)
class Sheets:
    data: bytes
    name: str
    pages: int
    #: The booklet numbers given to this download, first and last ("" when none).
    first_serial: str = ""
    last_serial: str = ""


def _copies(value) -> int:
    if value in (None, ""):
        return 1
    try:
        copies = int(value)
    except (TypeError, ValueError):
        copies = 0
    if not 1 <= copies <= MAX_COPIES:
        raise Rejected(f"copies must be 1 to {MAX_COPIES}.")
    return copies


def _subject(value) -> str:
    return clean_text(value or "", "subject", max_len=60, required=False)


def _too_many(pages: int) -> Rejected:
    return Rejected(
        f"That would be {pages} pages, more than {MAX_PAGES} in one download. Download one class at a time, "
        "or fewer copies each."
    )


def make(membership, product: str, *, kind: str = "blank", term_id: str = "", class_id: str = "",
         section: str = "", subject: str = "", copies=None, questions: int | None = None,
         options: str | None = None, title: str = "", class_name: str = "", term: str = "") -> Sheets:
    """The sheets as one PDF. Raises Rejected for anything wrong, pdf.RendererUnavailable when this server cannot
    make PDFs. `questions`, `options`, `title`, and for blank sheets `class_name` and `term`, are for an objective
    sheet made for a question paper."""
    if product not in SHEET_PRODUCTS:
        raise Rejected("There is no such kind of exam sheet.")
    if kind not in KINDS:
        raise Rejected("kind is blank, named or extra.")
    if kind == "extra" and product != "answer_sheet":
        raise Rejected("Extra sheets come from the answer sheet's design.")
    subject = _subject(subject)
    school = membership.school
    if not pdf.available():
        raise pdf.RendererUnavailable("PDFs cannot be made on this server just now.")

    if kind == "named":
        count = _copies(copies)
        roster = sources.sheet_roster(membership, term_id, class_id)
        if not roster.pupils:
            raise Rejected("There is nobody on this class's list for that term, so there are no named sheets to make.")
        design, _version = issuing.design_for(school, roster.section, product)
        fill = sheet_html.Fill(
            term=f"{roster.term_name} {roster.session_name}".strip(), subject=subject, class_name=roster.class_name,
            paper_title=title, questions=questions, options=options,
        )
        pupils = [
            sheet_html.Pupil(name=p.name, admission_number=p.admission_number, class_name=roster.class_name)
            for p in roster.pupils for _ in range(count)
        ]
        pages = sheet_html.pages_per_copy(design, fill) * len(pupils)
        if pages > MAX_PAGES:
            raise _too_many(pages)
        numbers = [""] * len(pupils)
        if product == "answer_booklet":
            numbers = serials.allocate(
                school, product, len(pupils), purpose=SerialBatch.Purpose.DOWNLOAD, membership=membership,
                class_id=class_id, term_id=term_id,
            )
        copies_list = [sheet_html.Copy(pupil=p, serial=n) for p, n in zip(pupils, numbers)]
        name = f"{design['settings']['title']} - {roster.class_name}" + (f" - {subject}" if subject else "")
        first, last = (numbers[0], numbers[-1]) if numbers and numbers[0] else ("", "")
    else:
        design, _version = issuing.design_for(school, section, product)
        fill = sheet_html.Fill(subject=subject, extra=kind == "extra", paper_title=title, questions=questions,
                               options=options, class_name=class_name, term=term)
        copies_list = [sheet_html.Copy()]
        pages = sheet_html.pages_per_copy(design, fill)
        name = ("Extra Sheet" if kind == "extra" else design["settings"]["title"]) + (f" - {subject}" if subject else "")
        first = last = ""

    look = school_look.school_look(school, design)
    data = draw(design, look, copies_list, fill)
    return Sheets(data=data, name=name, pages=pages, first_serial=first, last_serial=last)


def draw(design: dict, look, copies: list, fill) -> bytes:
    """The PDF of these copies. An objective sheet's answer boxes are drawn once and stamped on every copy."""
    if design["product"] != "objective_sheet":
        return pdf.html_to_pdf(sheet_html.build(design, look, copies, fill))
    per_copy = sheet_html.pages_per_copy(design, fill)
    base = pdf.html_to_pdf(sheet_html.build(design, look, copies, dataclasses.replace(fill, answers=False)))
    answers = pdf.html_to_pdf(sheet_html.answers_only(design, look, fill))
    return stamp.stamped(base, answers, [index % per_copy for index in range(per_copy * max(len(copies), 1))])


def preview(school, design: dict) -> bytes:
    """A design drawn with a sample pupil, so a long name and the boxes can be seen before it is published."""
    look = school_look.school_look(school, design)
    pupil = sheet_html.Pupil(
        name="Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀", admission_number="SKG/2026/0001", class_name="JSS 2 Gold",
    )
    fill = sheet_html.Fill(term="First Term 2026/2027", subject="Mathematics", class_name="JSS 2 Gold", sample=True)
    serial = "000123" if design["product"] == "answer_booklet" else ""
    return draw(design, look, [sheet_html.Copy(pupil=pupil, serial=serial)], fill)
