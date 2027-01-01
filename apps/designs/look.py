"""Everything about the school a printed document shows, read once: its name and brand kit, its colours, its logo
and the pictures of the signatures a design uses.

`fingerprint` changes whenever any of it changes, so an issued copy of a document (issuing.py) is made again when the
school's look changes, while the same look gives back the same copy.
"""

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass, field

from apps.media import audit
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError
from apps.sync.models import SyncRecord

from . import brand_kit, colours, pictures, templates
from .constants import APPEARANCE, APPEARANCE_ID

#: The largest picture read back from storage for a document (the media service's own ceiling for these categories).
_MAX_PICTURE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Signature:
    caption: str
    kind: str
    #: The picture as a data: address, or None when it cannot be printed (the line is left blank).
    picture: str | None


@dataclass(frozen=True)
class Look:
    school_name: str
    motto: str
    address: str
    contacts: tuple[str, ...]
    main: str
    accent: str
    #: The header logo and the watermark logo, as data: addresses, or None.
    logo: str | None
    watermark_logo: str | None
    signatures: tuple[Signature, ...]
    fingerprint: str
    #: The media files of the signatures used, so each use can be recorded.
    signature_assets: tuple = field(default=(), repr=False)


def _appearance(school) -> dict:
    record = SyncRecord.objects.filter(school=school, entity_type=APPEARANCE, entity_id=APPEARANCE_ID, deleted=False).first()
    return record.payload if record else {}


def _read(asset) -> bytes | None:
    try:
        return get_storage().read_bytes(asset.storage_key, max_bytes=_MAX_PICTURE_BYTES)
    except MediaStorageError:
        return None


def _small_logo(appearance: dict) -> bytes | None:
    logo = appearance.get("logo")
    if not isinstance(logo, str) or not logo:
        return None
    try:
        return base64.b64decode(logo, validate=True)
    except (binascii.Error, ValueError):
        return None


def school_look(school, design: dict) -> Look:
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    kit = brand_kit.read(school)
    appearance = _appearance(school)
    main, accent = colours.design_colours(settings, appearance)

    print_logo = brand_kit.print_logo(school)
    logo_bytes = (_read(print_logo) if print_logo is not None else None) or _small_logo(appearance)
    logo = watermark = None
    if logo_bytes and settings["header"]["logo"]:
        logo = pictures.data_uri(logo_bytes, max_side=pictures.pixels_for(template.header_logo_mm))
    if logo_bytes and settings["watermark"] == "logo":
        watermark = pictures.data_uri(logo_bytes, max_side=pictures.pixels_for(templates.watermark_mm(design["product"]), 150))

    marks = {mark["id"]: mark for mark in kit.get("marks", [])}
    signatures, used = [], []
    for wanted in settings.get("signatures", []):
        mark = marks.get(wanted["markId"])
        asset = brand_kit.mark_picture(school, wanted["markId"]) if mark else None
        picture = pictures.data_uri(_read(asset), max_side=pictures.pixels_for(45)) if asset is not None else None
        if asset is not None and picture is not None:
            used.append(asset)
        signatures.append(Signature(caption=wanted["caption"], kind=(mark or {}).get("kind", "signature"), picture=picture))

    contacts = tuple(value for value in (kit.get("phone"), kit.get("email"), kit.get("website")) if value)
    fingerprint = hashlib.sha256(json.dumps({
        "school": school.name,
        "kit": {key: kit.get(key) for key in ("motto", "address", "phone", "email", "website")},
        "colours": [main, accent],
        "logo": str(print_logo.id) if print_logo is not None else hashlib.sha256(logo_bytes or b"").hexdigest(),
        "signatures": [str(asset.id) for asset in used],
    }, sort_keys=True).encode()).hexdigest()

    return Look(
        school_name=school.name,
        motto=kit.get("motto", ""),
        address=kit.get("address", ""),
        contacts=contacts,
        main=main,
        accent=accent,
        logo=logo,
        watermark_logo=watermark,
        signatures=tuple(signatures),
        fingerprint=fingerprint,
        signature_assets=tuple(used),
    )


def record_signature_use(look: Look, *, membership, document_id: str) -> None:
    """Every time a signature or stamp is printed, its file's history says on what and for whom."""
    for asset in look.signature_assets:
        audit.record(asset.school, "printed_on_document", actor=membership, obj=asset, document=document_id)
