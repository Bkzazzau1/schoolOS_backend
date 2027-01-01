"""The ready-made templates a school starts a design from.

A template is a layout SkulGen draws (in WeasyPrint on the server, in the pdf package in the app) plus the starting
value of every setting the design format allows. A school never draws its own layout: it picks a template, changes
the settings the format allows and sees a preview, so nothing it makes can fail to print.

Templates are code, not records: each one is a layout both renderers must know. Adding one means adding it here,
to both renderers and to docs/contracts/design-format.md.
"""

from dataclasses import dataclass, field
from types import MappingProxyType


@dataclass(frozen=True)
class Template:
    key: str
    product: str
    title: str
    description: str
    #: How large the logo prints in the header: the longer side of the logo fills this many millimetres.
    header_logo_mm: float
    #: The starting value of every setting (see format.py for what each may be).
    defaults: MappingProxyType = field(repr=False)


#: How large a watermark logo prints (its longer side), whichever template.
WATERMARK_LOGO_MM = 110.0


def _report_card_defaults(**changes) -> MappingProxyType:
    settings = {
        "mainColour": None,
        "accentColour": None,
        "title": "Report Card",
        "header": {"logo": True, "motto": False, "address": False, "contacts": False},
        "watermark": "none",
        "show": {"admissionNumber": True, "position": True, "attendance": True, "photo": True, "gradingKey": True},
        "labels": {
            "subject": "Subject",
            "ca": "CA",
            "exam": "Exam",
            "total": "Total",
            "grade": "Grade",
            "position": "Position",
            "attendance": "Attendance",
            "average": "Average",
            "teacherComment": "Class teacher's comment",
            "headComment": "Head's comment",
        },
        "subjectOrder": "asCompiled",
        "subjectsFirst": [],
        "signatures": [],
        "footer": "",
    }
    settings.update(changes)
    return MappingProxyType(settings)


_REPORT_CARD_TEMPLATES = (
    Template(
        key="classic",
        product="report_card",
        title="Classic",
        description="The school's main colour across the top, with the logo beside the school's name.",
        header_logo_mm=24.0,
        defaults=_report_card_defaults(),
    ),
    Template(
        key="clean",
        product="report_card",
        title="Clean",
        description="A white page, with the school's colour in the headings and lines.",
        header_logo_mm=22.0,
        defaults=_report_card_defaults(),
    ),
)

#: Exam sheets (print.md 5): what pupils write their answers on. Each has the same two looks as the report card.
SHEET_TITLES = {
    "answer_booklet": "Answer Booklet",
    "answer_sheet": "Answer Sheet",
    "objective_sheet": "Objective Answer Sheet",
    "graph_sheet": "Graph Sheet",
}

_SHEET_INSTRUCTIONS = {
    "answer_booklet": "Write your name and admission number in the spaces above.\n"
                      "Answer in this booklet. Leave the margin for the examiner.\n"
                      "Do not tear out any page.",
    "answer_sheet": "Write your name and admission number in the spaces above. Answer on both sides.",
    "objective_sheet": "Use a pencil. Shade one box for each question, like this: \u25A0\n"
                       "To change an answer, rub it out completely.",
    "graph_sheet": "",
}


def sheet_defaults(product: str) -> MappingProxyType:
    """The starting value of every setting of an exam sheet (see sheet_format.py for what each may be)."""
    settings = {
        "mainColour": None,
        "accentColour": None,
        "title": SHEET_TITLES[product],
        "header": {"logo": True, "motto": False, "address": False, "contacts": False},
        "watermark": "none",
        "candidate": {
            "name": True, "admissionNumber": True, "class": True, "subject": True, "date": True, "term": True,
        },
        "instructions": _SHEET_INSTRUCTIONS[product],
        "footer": "",
    }
    if product == "answer_booklet":
        settings.update({
            "pages": 8, "marksTable": 10, "signatureLines": {"invigilator": True, "examiner": True},
            "ruling": "normal", "margin": True,
        })
    elif product == "answer_sheet":
        settings.update({
            "marksTable": 0, "signatureLines": {"invigilator": False, "examiner": False},
            "ruling": "normal", "margin": True,
        })
    elif product == "objective_sheet":
        settings.update({"questions": 50, "options": "ABCD", "scoreBox": True})
    elif product == "graph_sheet":
        settings.update({"grid": "2mm"})
    return MappingProxyType(settings)


_SHEET_TEMPLATES = tuple(
    Template(
        key=key,
        product=product,
        title=title,
        description=description,
        header_logo_mm=16.0,
        defaults=sheet_defaults(product),
    )
    for product in SHEET_TITLES
    for key, title, description in (
        ("classic", "Classic", "The school's main colour across the top, with the logo beside the school's name."),
        ("clean", "Clean", "A white page, with the school's colour in the lines."),
    )
)

#: Every template, by (product, key): the same key may name a template of each product.
TEMPLATES = {(template.product, template.key): template for template in (*_REPORT_CARD_TEMPLATES, *_SHEET_TEMPLATES)}


def for_product(product: str) -> list[Template]:
    return [template for template in TEMPLATES.values() if template.product == product]


def get(product: str, key) -> Template | None:
    return TEMPLATES.get((product, key)) if isinstance(key, str) else None
