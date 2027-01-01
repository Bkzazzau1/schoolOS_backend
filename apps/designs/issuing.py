"""Which design a card is printed with, and issuing a released card: drawing it once, freezing the copy, and giving
it the QR code that checks it."""

import dataclasses
import hashlib
import secrets
import unicodedata

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.media.generated import store_generated
from apps.media.storage import get_storage
from apps.sync.models import SyncRecord

from . import format as design_format, look as school_look, pdf, pictures, report_card_html
from .constants import PUBLISHED_DESIGN, SECTION, SECTION_SEPARATOR
from .models import IssuedDocument, SchoolDesignVersion
from .sources import ReportCardData

KIND = "report_card"
PRODUCT = "report_card"
OWNER_TYPE = "issued_document"
_MAX_PDF_BYTES = 25 * 1024 * 1024


def design_for(school, section: str, product: str = PRODUCT) -> tuple[dict, SchoolDesignVersion | None]:
    """The published design of this product a document of this section prints with: its section's own, else the
    school's, else the `classic` template as it comes. Exam sheets are chosen the same way. A card's section is a stage name ("Primary"): it matches a section by id, name or
    stage. When it matches sections with different designs, the school's own design is used rather than a guess."""
    published = {
        record.entity_id: record.payload
        for record in SyncRecord.objects.filter(school=school, entity_type=PUBLISHED_DESIGN, deleted=False)
    }
    key = (section or "").strip().casefold()
    chosen = None
    if key:
        found = {}
        for record in SyncRecord.objects.filter(school=school, entity_type=SECTION, deleted=False):
            payload = record.payload or {}
            names = {record.entity_id.casefold(), str(payload.get("name", "")).casefold(), str(payload.get("stage", "")).casefold()}
            design = published.get(f"{product}{SECTION_SEPARATOR}{record.entity_id}")
            if key in names and design is not None:
                found[design["checksum"]] = design
        if len(found) == 1:
            chosen = next(iter(found.values()))
    chosen = chosen or published.get(product)
    if chosen is None:
        return design_format.normalize({"format": 1, "product": product, "template": "classic"}), None
    version = SchoolDesignVersion.objects.filter(
        school=school, design_id=chosen["designId"], number=chosen["version"]
    ).first()
    return chosen["design"], version


def initials(name: str) -> str:
    """"Ƙasimu Ọlásùnkànmí Bello" -> "Ƙ. Ọ. B." - the first letter of each name, with its marks."""
    out = []
    for word in unicodedata.normalize("NFC", name or "").replace("-", " ").split():
        letters = [c for c in unicodedata.normalize("NFD", word)]
        start = next((i for i, c in enumerate(letters) if c.isalpha()), None)
        if start is None:
            continue
        first = letters[start]
        for c in letters[start + 1:]:
            if not unicodedata.combining(c):
                break
            first += c
        out.append(unicodedata.normalize("NFC", first).upper() + ".")
    return " ".join(out)[:24]


def check_url(token: str) -> str:
    return f"{settings.DOCUMENT_CHECK_URL.rstrip('/')}/{token}/"


def _frozen(card: ReportCardData) -> dict:
    data = dataclasses.asdict(card)
    data.pop("passport", None)
    return data


def preview(membership, card: ReportCardData) -> bytes:
    """A card that is not released yet, drawn as it is now with its notice: nothing is issued or kept."""
    design, _version = design_for(membership.school, card.section)
    look = school_look.school_look(membership.school, design)
    return pdf.html_to_pdf(report_card_html.build(design, look, card))


def replace_issued_report_card(school, card_id: str) -> int:
    """Every current copy of this card becomes `replaced` (its card was reopened for correction)."""
    return IssuedDocument.objects.filter(
        school=school, kind=KIND, subject_id=card_id, status=IssuedDocument.Status.VALID
    ).update(status=IssuedDocument.Status.REPLACED, status_changed_at=timezone.now())


def issue(membership, card: ReportCardData) -> tuple[IssuedDocument, bytes]:
    """The issued copy of this released card for its current version and the school's current design and look,
    made the first time it is asked for. Returns the copy and its PDF."""
    school = membership.school
    design, version = design_for(school, card.section)
    look = school_look.school_look(school, design)
    fingerprint = hashlib.sha256(f"{design_format.checksum(design)}:{look.fingerprint}".encode()).hexdigest()

    document = IssuedDocument.objects.filter(
        school=school, kind=KIND, subject_id=card.id, subject_version=card.version, fingerprint=fingerprint
    ).select_related("pdf").first()
    if document is not None and document.pdf is not None:
        return document, get_storage().read_bytes(document.pdf.storage_key, max_bytes=_MAX_PDF_BYTES)

    if document is None:
        try:
            with transaction.atomic():
                document = IssuedDocument.objects.create(
                    school=school, kind=KIND, subject_id=card.id, subject_version=card.version,
                    design_version=version, design=design, data=_frozen(card), fingerprint=fingerprint,
                    token=secrets.token_urlsafe(24), initials=initials(card.student_name),
                    session=card.session, term=card.term, issued_for=membership,
                )
        except IntegrityError:  # made at the same moment by another request
            document = IssuedDocument.objects.get(
                school=school, kind=KIND, subject_id=card.id, subject_version=card.version, fingerprint=fingerprint
            )

    html = report_card_html.build(design, look, card, qr=pictures.qr_data_uri(check_url(document.token)))
    data = pdf.html_to_pdf(html)
    with transaction.atomic():
        locked = IssuedDocument.objects.select_for_update().select_related("pdf").get(id=document.id)
        if locked.pdf is not None:  # another request finished first: theirs is the copy
            return locked, get_storage().read_bytes(locked.pdf.storage_key, max_bytes=_MAX_PDF_BYTES)
        asset = store_generated(
            school, owner_type=OWNER_TYPE, owner_id=str(locked.id), category="issued_document",
            file_name=f"report-card-{card.id}-v{card.version}.pdf", data=data, mime_type="application/pdf",
            made_for=membership,
        )
        locked.pdf = asset
        locked.pdf_sha256 = asset.checksum_sha256
        locked.save(update_fields=["pdf", "pdf_sha256"])
        IssuedDocument.objects.filter(
            school=school, kind=KIND, subject_id=card.id, subject_version__lt=card.version, status=IssuedDocument.Status.VALID
        ).update(status=IssuedDocument.Status.REPLACED, status_changed_at=timezone.now())
        school_look.record_signature_use(look, membership=membership, document_id=str(locked.id))
    return locked, data
