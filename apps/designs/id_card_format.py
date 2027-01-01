"""The settings of a student ID card's design (print.md 5, docs/contracts/design-format.md "Student ID cards").

A card keeps the bank-card size (85.6 x 53.98 mm) the app already prints, and the rule that nothing about a pupil's
health, family, fees or date of birth, and never a home address, appears on it. The design chooses how it looks and
which of the pupil's school details show; the pupil's name, the expiry date and the QR code that checks the card are
always on it. The back, when there is one, tells whoever finds a lost card how to return it to the school: the
school's own address and contacts from the brand kit, never the pupil's.

Each card stops being valid on the date the school chooses (`expiresOn`). A draft may be saved without one, but a
design cannot be published without a date still to come (checks.py), and no card is issued once it has passed.
"""

import datetime
from typing import Any

from apps.core.errors import Rejected

from . import format as design_format

PRODUCT = "id_card"

ORIENTATIONS = ("landscape", "portrait")
PHOTO_POSITIONS = ("left", "right")
_HEADER = ("logo", "motto")
FIELDS = ("class", "admissionNumber", "studentCode")
BACK = ("show", "address", "contacts")
#: A card has room for the faint logo, not the school's name written across it.
WATERMARKS = ("none", "logo")
#: One signature or stamp: a card has room for no more.
MAX_SIGNATURES = 1
#: How far ahead a card may be valid for.
MAX_YEARS = 10


def settings(given: dict, defaults: dict) -> dict:
    """The complete settings of an ID card design: every setting filled in. Raises Rejected for anything wrong."""
    design_format._only(given, set(defaults), "settings")
    out = defaults
    for key in ("mainColour", "accentColour"):
        if key in given:
            out[key] = design_format._colour(given[key], f"settings.{key}")
    if "title" in given:
        out["title"] = design_format.clean_text(given["title"], "settings.title", max_len=30)
    if "orientation" in given:
        out["orientation"] = design_format._choice(given["orientation"], ORIENTATIONS, "settings.orientation")
    if "header" in given:
        out["header"] = design_format._switches(given["header"], _HEADER, defaults["header"], "settings.header")
    if "watermark" in given:
        out["watermark"] = design_format._choice(given["watermark"], WATERMARKS, "settings.watermark")
    if "photo" in given:
        if not isinstance(given["photo"], bool):
            raise Rejected("settings.photo must be on or off.")
        out["photo"] = given["photo"]
    if "photoPosition" in given:
        out["photoPosition"] = design_format._choice(given["photoPosition"], PHOTO_POSITIONS, "settings.photoPosition")
    if "fields" in given:
        out["fields"] = design_format._switches(given["fields"], FIELDS, defaults["fields"], "settings.fields")
    if "expiresOn" in given:
        out["expiresOn"] = expiry(given["expiresOn"])
    if "back" in given:
        out["back"] = design_format._switches(given["back"], BACK, defaults["back"], "settings.back")
    if "backText" in given:
        out["backText"] = design_format.clean_text(
            given["backText"], "settings.backText", max_len=240, required=False, lines=4
        )
    if "signatures" in given:
        signatures = design_format._signatures(given["signatures"])
        if len(signatures) > MAX_SIGNATURES:
            raise Rejected("An ID card has room for one signature or stamp.")
        out["signatures"] = signatures
    return out


def expiry(value: Any) -> str | None:
    """A date as YYYY-MM-DD, or None for one not chosen yet."""
    if value is None:
        return None
    try:
        day = datetime.date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        day = None
    if day is None:
        raise Rejected("settings.expiresOn must be a date like 2027-07-31, or empty until one is chosen.")
    return day.isoformat()


def expiry_problem(expires_on: str | None, today: datetime.date) -> str | None:
    """Why cards cannot be issued with this expiry date, or None when they can."""
    if expires_on is None:
        return "Choose the date these ID cards stop being valid."
    day = datetime.date.fromisoformat(expires_on)
    if day <= today:
        return "The ID cards' expiry date has passed. Choose a later date and publish the design again."
    if (day - today).days > MAX_YEARS * 366:
        return f"An ID card may be valid for at most {MAX_YEARS} years. Choose an earlier date."
    return None
