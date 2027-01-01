"""What must be right before a design is published, so that nothing printed from it comes out wrong.

Each problem says what to fix, in words the owner can act on. The lengths of titles, labels and the footer are already
limited by the design format so they fit; the server's renderer checks the rest against long sample data.
"""

import base64
import binascii
import io
from dataclasses import dataclass

from django.utils import timezone

from PIL import Image, UnidentifiedImageError

from apps.sync.models import SyncRecord

from . import brand_kit, colours, id_card_format, templates
from .constants import APPEARANCE, APPEARANCE_ID, PRINTABLE_IMAGE_TYPES
from .handlers import section_record

#: The least sharpness, in dots per inch, a logo needs where it prints. Below this it looks blurred on paper.
MIN_LOGO_DPI = 200
#: A watermark prints faint and large, so it may be less sharp.
MIN_WATERMARK_DPI = 100


@dataclass(frozen=True)
class Problem:
    code: str
    message: str

    def as_json(self) -> dict:
        return {"code": self.code, "message": self.message}


def problems(school, design: dict, *, section: str | None) -> list[Problem]:
    """Everything that stops this (already normalized) design from being published. Empty means it is ready."""
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    kit = brand_kit.read(school)
    appearance = _appearance(school)
    found: list[Problem] = []

    if section is not None and section_record(school, section) is None:
        found.append(Problem("section_missing", "This design is for a section the school no longer has."))

    found += _colour_problems(settings, appearance)
    found += _logo_problems(school, settings, template, appearance)

    header = settings["header"]
    # An ID card's address and contacts print on its back, for whoever finds a lost card.
    back = settings.get("back", {}) if design["product"] == id_card_format.PRODUCT else {}
    where = " on the back" if back else ""
    if header["motto"] and not kit.get("motto"):
        found.append(Problem("motto_missing", "Add the school's motto to the brand kit, or turn the motto off."))
    if (header.get("address") or (back.get("show") and back.get("address"))) and not kit.get("address"):
        found.append(Problem(
            "address_missing", f"Add the school's address to the brand kit, or turn the address off{where}.",
        ))
    if (header.get("contacts") or (back.get("show") and back.get("contacts"))) \
            and not any(kit.get(key) for key in ("phone", "email", "website")):
        found.append(Problem(
            "contacts_missing",
            f"Add a phone number, email or website to the brand kit, or turn the contacts off{where}.",
        ))
    if design["product"] == id_card_format.PRODUCT:
        problem = id_card_format.expiry_problem(settings["expiresOn"], timezone.localdate())
        if problem:
            found.append(Problem("expiry_missing" if settings["expiresOn"] is None else "expiry_wrong", problem))

    marks = {mark["id"]: mark for mark in kit.get("marks", [])}
    for signature in settings.get("signatures", []):
        mark = marks.get(signature["markId"])
        if mark is None:
            found.append(Problem(
                "signature_missing",
                f"The signature for \"{signature['caption']}\" is no longer in the brand kit. Choose another.",
            ))
            continue
        picture = brand_kit.mark_picture(school, mark["id"])
        if picture is None:
            found.append(Problem(
                "signature_no_picture",
                f"Add a picture of the {mark['kind']} \"{mark['label']}\" to the brand kit before using it.",
            ))
        elif picture.mime_type not in PRINTABLE_IMAGE_TYPES:
            found.append(Problem(
                "signature_wrong_type",
                f"The picture of \"{mark['label']}\" must be a PNG or JPEG to print. Add it again as one.",
            ))
    return found


def _appearance(school) -> dict:
    record = SyncRecord.objects.filter(
        school=school, entity_type=APPEARANCE, entity_id=APPEARANCE_ID, deleted=False
    ).first()
    return record.payload if record else {}


def _colour_problems(settings: dict, appearance: dict) -> list[Problem]:
    main, accent = colours.design_colours(settings, appearance)
    found = []
    if colours.contrast(colours.PAPER, main) < colours.MIN_TEXT_CONTRAST:
        found.append(Problem(
            "main_colour_too_light",
            "White writing on the main colour, and the main colour on white paper, would be hard to read. "
            "Choose a darker main colour.",
        ))
    if colours.contrast(colours.INK, accent) < colours.MIN_TEXT_CONTRAST:
        found.append(Problem(
            "accent_colour_too_dark",
            "Dark writing on the accent colour would be hard to read. Choose a lighter accent colour.",
        ))
    return found


def _logo_problems(school, settings: dict, template, appearance: dict) -> list[Problem]:
    wanted = []
    if settings["header"]["logo"]:
        wanted.append(("header", template.header_logo_mm, MIN_LOGO_DPI))
    if settings["watermark"] == "logo":
        wanted.append(("watermark", templates.watermark_mm(template.product), MIN_WATERMARK_DPI))
    if not wanted:
        return []

    printed = brand_kit.print_logo(school)
    if printed is not None:
        if printed.mime_type not in PRINTABLE_IMAGE_TYPES:
            return [Problem("logo_wrong_type", "The print logo must be a PNG or JPEG. Add it again as one.")]
        size = max(printed.width or 0, printed.height or 0)
    else:
        size = _small_logo_size(appearance.get("logo"))
        if size is None:
            return [Problem("logo_missing", "Add the school's logo, or turn the logo off.")]

    found = []
    for where, millimetres, dpi in wanted:
        needed = round(millimetres / 25.4 * dpi)
        if size < needed:
            found.append(Problem(
                "logo_too_small",
                f"The logo is {size} pixels across, too small to print sharply as the {where} "
                f"(it needs at least {needed}). Add a larger print logo to the brand kit"
                + (", or turn the watermark off." if where == "watermark" else "."),
            ))
    return found


def _small_logo_size(logo) -> int | None:
    """The longer side, in pixels, of the small logo kept in the appearance record (base64 PNG or JPEG)."""
    if not isinstance(logo, str) or not logo:
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(logo, validate=True))) as image:
            return max(image.size)
    except (binascii.Error, ValueError, UnidentifiedImageError, OSError):
        return None
