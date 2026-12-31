"""What SkulGen Print orders get from designs (apps/printing/sources.py), registered from DesignsConfig.ready().

An order prints the very copies the QR codes check: each released card's issued copy (issuing.issue), made now only
if it was never made for the card's current version, design and look.
"""

import uuid

from apps.printing.sources import IssuedCopy

from . import issuing, pdf, sources
from .models import IssuedDocument


class CannotMakePdfs(RuntimeError):
    """This server cannot make PDFs just now; the print worker tries again later."""

    code = "pdf_unavailable"


def issue(membership, card_id: str) -> IssuedCopy | None:
    card = sources.report_card(membership, card_id)
    if card is None or not card.released:
        return None
    if not pdf.available():
        raise CannotMakePdfs("PDFs cannot be made on this server just now.")
    document, data = issuing.issue(membership, card)
    return IssuedCopy(id=str(document.id), card_version=document.subject_version, pdf=data)


def copy_statuses(school, ids: list[str]) -> dict[str, str]:
    wanted = []
    for value in ids:
        try:
            wanted.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    rows = IssuedDocument.objects.filter(school=school, id__in=wanted).values_list("id", "status")
    return {str(found): status for found, status in rows}


def shows_photo(school, section: str) -> bool:
    design, _version = issuing.design_for(school, section)
    return bool(design["settings"]["show"]["photo"])
