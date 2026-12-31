"""A report card as HTML, drawn from a design (format.py), the school's look (look.py) and the card's own contents
(sources.ReportCardData). pdf.html_to_pdf turns it into the PDF.

The design decides how it looks and which optional parts show. What it shows comes only from the card: marks,
grades, the average, the position, attendance and comments are printed exactly as the report card holds them.
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from django.template import Context, Engine
from django.utils import timezone

from . import pictures, templates
from .look import Look
from .sources import ReportCardData

_ENGINE = Engine(dirs=[str(Path(__file__).resolve().parent / "html")], autoescape=True)

STATE_LABELS = {"draft": "draft", "submitted": "submitted", "reviewed": "reviewed"}


def format_mark(value: float) -> str:
    """One decimal place, without a trailing ".0" - the app's formatMark, rounding halves up the same way."""
    text = str(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    return text[:-2] if text.endswith(".0") else text


def _whole(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _part(score, maximum) -> str:
    return "-" if score is None or maximum is None else f"{format_mark(score)}/{format_mark(maximum)}"


def ordered_subjects(subjects, settings) -> list:
    """The subjects the design names first, in its order, then the rest as compiled or alphabetically."""
    first = [name.casefold() for name in settings["subjectsFirst"]]
    rank = {name: position for position, name in enumerate(first)}
    named = sorted((s for s in subjects if s.subject.casefold() in rank), key=lambda s: rank[s.subject.casefold()])
    rest = [s for s in subjects if s.subject.casefold() not in rank]
    if settings["subjectOrder"] == "alphabetical":
        rest.sort(key=lambda s: s.subject.casefold())
    return named + rest


def _rows(card: ReportCardData, settings, has_parts: bool) -> list[dict]:
    rows = []
    for line in ordered_subjects(card.subjects, settings):
        if has_parts:
            total = "-" if line.percent is None else format_mark(line.percent)
        else:
            total = "Not recorded" if line.percent is None else f"{_whole(line.percent)}%"
        rows.append({
            "subject": line.subject,
            "ca": _part(line.ca_score, line.ca_maximum),
            "exam": _part(line.exam_score, line.exam_maximum),
            "total": total,
            "grade": line.grade or "-",
        })
    return rows


def _grading_key(key) -> list[tuple[str, str]]:
    out, ceiling = [], 100
    for grade, lowest in key:
        lowest = int(lowest)
        out.append((grade, f"{lowest}-{ceiling}"))
        ceiling = lowest - 1
    return out


def build(design: dict, look: Look, card: ReportCardData, *, qr: str | None = None, sample: bool = False) -> str:
    """The card's HTML. `qr` is the check code (pictures.qr_data_uri) of an issued copy; `sample` marks a preview."""
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    has_parts = any(line.has_parts for line in card.subjects)
    show = settings["show"]
    header = settings["header"]

    if sample:
        banner = "SAMPLE - not a real pupil's report card"
    elif not card.released:
        banner = f"NOT YET RELEASED - {STATE_LABELS.get(card.state, card.state).upper()}"
    else:
        banner = ""

    position = ""
    if show["position"] and card.class_position is not None:
        position = f"{card.class_position} of {card.class_size}" if card.class_size else str(card.class_position)

    context = {
        "template": template.key,
        "settings": settings,
        "labels": settings["labels"],
        "look": look,
        "logo_mm": template.header_logo_mm,
        "motto": look.motto if header["motto"] else "",
        "address": look.address if header["address"] else "",
        "contacts": " · ".join(look.contacts) if header["contacts"] else "",
        "card": card,
        "class_line": card.class_name if not card.section else f"{card.class_name} ({card.section})",
        "admission_number": card.admission_number if show["admissionNumber"] else "",
        "attendance": f"{card.attendance_percent}%" if show["attendance"] and card.attendance_percent is not None else "",
        "passport": _passport(card, show["photo"]),
        "has_parts": has_parts,
        "rows": _rows(card, settings, has_parts),
        "average": "-" if card.overall_average is None else f"{_whole(card.overall_average)}%",
        "overall_grade": card.overall_grade,
        "position": position,
        "grading_key": _grading_key(card.grading_key) if show["gradingKey"] and card.grading_key else [],
        "signatures": look.signatures,
        "footer": settings["footer"],
        "banner": banner,
        "qr": qr,
        "released_on": _released_on(card),
        "watermark": settings["watermark"],
    }
    return _ENGINE.get_template("report_card.html").render(Context(context))


def _passport(card: ReportCardData, wanted: bool) -> str | None:
    if not wanted or not card.passport:
        return None
    # The photo box is 30 x 40 mm.
    return pictures.data_uri(card.passport, max_side=pictures.pixels_for(40))


def _released_on(card: ReportCardData) -> str:
    if not card.released or not card.released_at:
        return ""
    try:
        when = datetime.fromisoformat(card.released_at)
    except ValueError:
        return card.released_at[:10]
    return long_date(when)


def long_date(when: datetime) -> str:
    """"18 December 2026", on the school's own clock (the server keeps times in UTC)."""
    if timezone.is_aware(when):
        when = timezone.localtime(when)
    return f"{when.day} {when.strftime('%B %Y')}"
