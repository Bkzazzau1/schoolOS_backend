"""A question paper's objective answer sheet (print.md 5): the school's objective sheet design, with exactly the
paper's multiple-choice questions and options, and its title, class, subject and term printed on it.

Questions are numbered afresh in each section of a paper, so a sheet is for one section made only of multiple-choice
questions: its question 12 is the section's question 12. Only an approved paper has one, so the sheet never differs
from the paper that is printed.
"""

from apps.core.errors import Rejected
from apps.designs import shared

from . import sealing
from .constants import PaperState, QuestionType
from .content import section_name
from .paper_html import default_title

KINDS = ("blank", "named")


def objective_sections(document: dict) -> list[int]:
    """The sections (by place) made only of multiple-choice questions."""
    return [
        index for index, section in enumerate(document.get("sections", []))
        if section["questions"] and all(q["type"] == QuestionType.CHOICE for q in section["questions"])
    ]


def make(membership, paper, *, kind: str, section=None) -> shared.ExamSheets:
    """The sheet as a PDF. Raises Rejected, shared.RendererUnavailable."""
    if kind not in KINDS:
        raise Rejected("kind is blank or named.")
    if paper.state != PaperState.APPROVED:
        raise Rejected("Approve the paper first, so its answer sheet matches the paper that is printed.")
    document = sealing.open_paper(paper)
    found = objective_sections(document)
    if not found:
        raise Rejected("This paper has no section of multiple-choice questions only, so it has no objective answer sheet.")
    if section in (None, ""):
        index = found[0]
    else:
        try:
            index = int(section)
        except (TypeError, ValueError):
            index = -1
        if index not in found:
            raise Rejected("That section is not one of multiple-choice questions only.")
    chosen = document["sections"][index]
    questions = len(chosen["questions"])
    if questions > shared.MAX_SHEET_QUESTIONS:
        raise Rejected(f"An objective sheet holds at most {shared.MAX_SHEET_QUESTIONS} questions.")
    options = "ABCDE" if any(len(q.get("options") or []) > 4 for q in chosen["questions"]) else "ABCD"
    title = paper.title or default_title(paper)
    if len(document["sections"]) > 1:
        title = f"{title} · {section_name(chosen, index)}"
    academic_class = paper.class_subject.academic_class
    return shared.exam_sheets(
        membership, "objective_sheet", kind=kind, term_id=str(paper.term_id), class_id=str(academic_class.id),
        section=academic_class.section or "", subject=paper.class_subject.subject.name, questions=questions,
        options=options, title=title, class_name=academic_class.name,
        term=f"{paper.term.name} {paper.term.session.name}",
    )
