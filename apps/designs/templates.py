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


TEMPLATES = {
    template.key: template
    for template in (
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
}


def for_product(product: str) -> list[Template]:
    return [template for template in TEMPLATES.values() if template.product == product]


def get(product: str, key) -> Template | None:
    template = TEMPLATES.get(key) if isinstance(key, str) else None
    return template if template is not None and template.product == product else None
