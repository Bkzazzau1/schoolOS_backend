"""The design format: one versioned JSON document that describes how a school's document looks.

    {"format": 1, "product": "report_card", "template": "classic", "settings": {...}}

The server and the app both read it (docs/contracts/design-format.md), and both refuse a setting they do not know
rather than skip it, so a design never prints differently on the two sides. A setting left out takes its template's
starting value; what is stored is always the complete document, every setting filled in.

A design only changes how a document looks. Results, names, comments, the QR code, margins and the smallest text
size are not settings at all, so no design can type over them.
"""

import copy
import hashlib
import json
import re
from typing import Any

from apps.core.errors import Rejected

from . import templates

FORMAT = 1
#: The report card, the exam sheets (sheet_format.SHEET_PRODUCTS) and the student ID card, repeated here so this
#: module stands alone.
PRODUCTS = ("report_card", "answer_booklet", "answer_sheet", "objective_sheet", "graph_sheet", "id_card")

_COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")
MARK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
# Letters, marks, digits, punctuation and spaces; never a control character.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def normalize(document: Any, *, product: str | None = None) -> dict:
    """The complete, checked design document. Raises Rejected naming the first thing wrong."""
    if not isinstance(document, dict):
        raise Rejected("design must be a design document.")
    _only(document, {"format", "product", "template", "settings"}, "design")
    version = document.get("format")
    if isinstance(version, bool) or version != FORMAT:
        raise Rejected(f"design.format must be {FORMAT}: this server does not know any other.")
    if document.get("product") not in PRODUCTS:
        raise Rejected("design.product is not a product SkulGen designs.")
    if product is not None and document["product"] != product:
        raise Rejected("design.product does not match this design.")
    template = templates.get(document["product"], document.get("template"))
    if template is None:
        raise Rejected("design.template is not one of SkulGen's templates for this product.")
    settings = document.get("settings", {})
    if not isinstance(settings, dict):
        raise Rejected("design.settings must be a set of settings.")
    defaults = copy.deepcopy(dict(template.defaults))
    if template.product == "report_card":
        checked = _report_card(settings, defaults)
    elif template.product == "id_card":
        from . import id_card_format

        checked = id_card_format.settings(settings, defaults)
    else:
        from . import sheet_format

        checked = sheet_format.settings(template.product, settings, defaults)
    return {"format": FORMAT, "product": template.product, "template": template.key, "settings": checked}


def checksum(document: dict) -> str:
    """The same for the same design whatever order its keys arrived in."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# -- the report card -----------------------------------------------------------------------------------------------

_HEADER = ("logo", "motto", "address", "contacts")
_SHOW = ("admissionNumber", "position", "attendance", "photo", "gradingKey")
_LABELS = {
    "subject": 30,
    "ca": 30,
    "exam": 30,
    "total": 30,
    "grade": 30,
    "position": 30,
    "attendance": 30,
    "average": 30,
    "teacherComment": 40,
    "headComment": 40,
}
WATERMARKS = ("none", "logo", "schoolName")
SUBJECT_ORDERS = ("asCompiled", "alphabetical")
MAX_SIGNATURES = 3
MAX_SUBJECTS_FIRST = 30


def _report_card(given: dict, defaults: dict) -> dict:
    _only(given, set(defaults), "settings")
    out = defaults
    for key in ("mainColour", "accentColour"):
        if key in given:
            out[key] = _colour(given[key], f"settings.{key}")
    if "title" in given:
        out["title"] = clean_text(given["title"], "settings.title", max_len=40)
    if "header" in given:
        out["header"] = _switches(given["header"], _HEADER, defaults["header"], "settings.header")
    if "watermark" in given:
        out["watermark"] = _choice(given["watermark"], WATERMARKS, "settings.watermark")
    if "show" in given:
        out["show"] = _switches(given["show"], _SHOW, defaults["show"], "settings.show")
    if "labels" in given:
        out["labels"] = _labels(given["labels"], defaults["labels"])
    if "subjectOrder" in given:
        out["subjectOrder"] = _choice(given["subjectOrder"], SUBJECT_ORDERS, "settings.subjectOrder")
    if "subjectsFirst" in given:
        out["subjectsFirst"] = _subjects_first(given["subjectsFirst"])
    if "signatures" in given:
        out["signatures"] = _signatures(given["signatures"])
    if "footer" in given:
        out["footer"] = clean_text(given["footer"], "settings.footer", max_len=160, required=False, lines=2)
    return out


def _labels(value: Any, defaults: dict) -> dict:
    if not isinstance(value, dict):
        raise Rejected("settings.labels must be a set of labels.")
    _only(value, set(_LABELS), "settings.labels")
    out = dict(defaults)
    for key, max_len in _LABELS.items():
        if key in value:
            out[key] = clean_text(value[key], f"settings.labels.{key}", max_len=max_len)
    return out


def _subjects_first(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise Rejected("settings.subjectsFirst must be a list of subjects.")
    if len(value) > MAX_SUBJECTS_FIRST:
        raise Rejected(f"settings.subjectsFirst may name at most {MAX_SUBJECTS_FIRST} subjects.")
    out, seen = [], set()
    for item in value:
        name = clean_text(item, "settings.subjectsFirst", max_len=60)
        if name.casefold() in seen:
            raise Rejected(f"settings.subjectsFirst names {name} twice.")
        seen.add(name.casefold())
        out.append(name)
    return out


def _signatures(value: Any) -> list[dict]:
    if not isinstance(value, list):
        raise Rejected("settings.signatures must be a list.")
    if len(value) > MAX_SIGNATURES:
        raise Rejected(f"A report card has room for at most {MAX_SIGNATURES} signatures.")
    out, seen = [], set()
    for item in value:
        if not isinstance(item, dict):
            raise Rejected("Each of settings.signatures must name a signature and its caption.")
        _only(item, {"markId", "caption"}, "settings.signatures")
        mark_id = item.get("markId")
        if not isinstance(mark_id, str) or not MARK_ID.fullmatch(mark_id):
            raise Rejected("settings.signatures.markId must name a signature or stamp in the brand kit.")
        if mark_id in seen:
            raise Rejected("settings.signatures names the same signature twice.")
        seen.add(mark_id)
        out.append({"markId": mark_id, "caption": clean_text(item.get("caption"), "settings.signatures.caption", max_len=40)})
    return out


# -- small checks --------------------------------------------------------------------------------------------------


def _only(value: dict, known: set, label: str) -> None:
    unknown = sorted(str(key) for key in value if key not in known)
    if unknown:
        raise Rejected(f"{label} has a setting this server does not know: {unknown[0]}.")


def _switches(value: Any, keys: tuple, defaults: dict, label: str) -> dict:
    if not isinstance(value, dict):
        raise Rejected(f"{label} must be a set of on/off switches.")
    _only(value, set(keys), label)
    out = dict(defaults)
    for key in keys:
        if key in value:
            if not isinstance(value[key], bool):
                raise Rejected(f"{label}.{key} must be on or off.")
            out[key] = value[key]
    return out


def _choice(value: Any, options: tuple, label: str) -> str:
    if not isinstance(value, str) or value not in options:
        raise Rejected(f"{label} must be one of: {', '.join(options)}.")
    return value


def _colour(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _COLOUR.fullmatch(value):
        raise Rejected(f"{label} must be a colour like #0B5D3B, or empty for the school's own colours.")
    return value.upper()


def clean_text(value: Any, label: str, *, max_len: int, required: bool = True, lines: int = 1) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Rejected(f"{label} must be text.")
    value = "\n".join(" ".join(line.split()) for line in value.strip().splitlines())
    if _CONTROL.search(value):
        raise Rejected(f"{label} has a character that cannot be printed.")
    if value.count("\n") >= lines:
        raise Rejected(f"{label} may have at most {lines} line{'s' if lines > 1 else ''}.")
    if required and not value:
        raise Rejected(f"{label} cannot be empty.")
    if len(value) > max_len:
        raise Rejected(f"{label} is too long: at most {max_len} characters.")
    return value
