"""The settings of an exam sheet's design (print.md 5, docs/contracts/design-format.md "Exam sheets").

An exam sheet is what pupils write their answers on: an answer booklet, a single answer sheet (and the extra sheet
drawn from its design), an objective sheet to shade, or a graph sheet. Like a report card, a design only changes how
it looks and which boxes it asks for. The corner marks and spacing of an objective sheet are fixed, so sheets already
printed could be read by a phone's camera if that is ever built.
"""

from typing import Any

from apps.core.errors import Rejected

from . import format as design_format

SHEET_PRODUCTS = ("answer_booklet", "answer_sheet", "objective_sheet", "graph_sheet")

_HEADER = ("logo", "motto", "address", "contacts")
CANDIDATE = ("name", "admissionNumber", "class", "subject", "date", "term")
SIGNATURE_LINES = ("invigilator", "examiner")
BOOKLET_PAGES = (4, 8, 12, 16)
RULINGS = ("narrow", "normal", "wide")
#: The space between ruled lines, in millimetres.
RULING_MM = {"narrow": 7.0, "normal": 8.0, "wide": 10.0}
OPTIONS = ("ABCD", "ABCDE")
GRIDS = ("1mm", "2mm", "5mm")
MIN_QUESTIONS, MAX_QUESTIONS = 5, 200
MAX_MARKS_ROWS = {"answer_booklet": 20, "answer_sheet": 10}


def settings(product: str, given: dict, defaults: dict) -> dict:
    """The complete settings of a sheet design: every setting filled in. Raises Rejected for anything wrong."""
    _only = design_format._only
    _only(given, set(defaults), "settings")
    out = defaults
    for key in ("mainColour", "accentColour"):
        if key in given:
            out[key] = design_format._colour(given[key], f"settings.{key}")
    if "title" in given:
        out["title"] = design_format.clean_text(given["title"], "settings.title", max_len=40)
    if "header" in given:
        out["header"] = design_format._switches(given["header"], _HEADER, defaults["header"], "settings.header")
    if "watermark" in given:
        out["watermark"] = design_format._choice(given["watermark"], design_format.WATERMARKS, "settings.watermark")
    if "candidate" in given:
        out["candidate"] = design_format._switches(given["candidate"], CANDIDATE, defaults["candidate"], "settings.candidate")
    if "instructions" in given:
        out["instructions"] = design_format.clean_text(
            given["instructions"], "settings.instructions", max_len=600, required=False, lines=8
        )
    if "footer" in given:
        out["footer"] = design_format.clean_text(given["footer"], "settings.footer", max_len=160, required=False, lines=2)
    if "pages" in given:
        out["pages"] = _number_in(given["pages"], BOOKLET_PAGES, "settings.pages", "4, 8, 12 or 16 pages")
    if "marksTable" in given:
        out["marksTable"] = _whole(given["marksTable"], 0, MAX_MARKS_ROWS[product], "settings.marksTable")
    if "signatureLines" in given:
        out["signatureLines"] = design_format._switches(
            given["signatureLines"], SIGNATURE_LINES, defaults["signatureLines"], "settings.signatureLines"
        )
    if "ruling" in given:
        out["ruling"] = design_format._choice(given["ruling"], RULINGS, "settings.ruling")
    if "margin" in given:
        out["margin"] = _switch(given["margin"], "settings.margin")
    if "questions" in given:
        out["questions"] = _whole(given["questions"], MIN_QUESTIONS, MAX_QUESTIONS, "settings.questions")
    if "options" in given:
        out["options"] = design_format._choice(given["options"], OPTIONS, "settings.options")
    if "scoreBox" in given:
        out["scoreBox"] = _switch(given["scoreBox"], "settings.scoreBox")
    if "grid" in given:
        out["grid"] = design_format._choice(given["grid"], GRIDS, "settings.grid")
    if not any(out["candidate"].get(key) for key in ("name", "admissionNumber")):
        raise Rejected("A sheet must ask for the pupil's name or admission number, or nobody can tell whose it is.")
    return out


def _switch(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise Rejected(f"{label} must be on or off.")
    return value


def _whole(value: Any, lowest: int, highest: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lowest <= value <= highest:
        raise Rejected(f"{label} must be a whole number from {lowest} to {highest}.")
    return value


def _number_in(value: Any, allowed: tuple, label: str, words: str) -> int:
    if isinstance(value, bool) or value not in allowed:
        raise Rejected(f"{label} must be {words}.")
    return value
