"""Student ID cards from the server (print.md 5): issuing each pupil's card with its own QR code, and drawing them.

A pupil's card is an IssuedDocument of kind "id_card". Its token is what the card's QR code opens (web.verify), which
says whether the card is the pupil's current one, who it belongs to and when it expires.

- The same pupil, with the same details, photograph, design and look, keeps the same card: printing it again gives
  back the same QR code, so reprinting a page of cards changes nothing.
- When anything on the card changes (a new class, a corrected name, a new photograph, a new design or expiry date),
  printing it gives the pupil a new card, the next number, and their older cards become `replaced`.
- Replacing a lost card gives a new card even when nothing changed, and the older cards become `cancelled`, so the
  lost one says so when scanned.
- A plastic card ordered from SkulGen Print is issued `pending` (apps/printing), and becomes valid, replacing the
  older cards, only when the order is delivered (activate); if the order is cancelled, or its files made again,
  the pending cards are cancelled (cancel_pending).

Nothing about a pupil's health, family, fees, date of birth or address is ever on a card (sources.IdCardPupil).
"""

import dataclasses
import datetime
import hashlib
import json
import secrets
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors import Rejected

from . import format as design_format, id_card_html, id_card_format, look as school_look, pdf, pictures, sources
from .issuing import check_url, design_for, initials
from .models import IssuedDocument

KIND = id_card_format.PRODUCT
#: The most cards drawn at once, so a file is made well within a request's time (about eight seconds for a hundred).
MAX_CARDS = 100
#: The photo box is 22 x 27 mm at most.
_PHOTO_MM = 27

_SAMPLE = id_card_html.Card(
    name="Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀", class_name="JSS 2 Gold", admission_number="SKG/2026/0001",
    student_code="SEC-2026-0001", valid_until="",
)


def long_date(iso: str) -> str:
    """"2027-07-31" -> "31 July 2027"."""
    day = datetime.date.fromisoformat(iso)
    return f"{day.day} {day.strftime('%B %Y')}"


def preview(school, design: dict) -> bytes:
    """A design's sample card, front and back, with the school's own look."""
    look = school_look.school_look(school, design)
    expires = design["settings"]["expiresOn"]
    card = dataclasses.replace(_SAMPLE, valid_until=long_date(expires) if expires else "the date you choose")
    return pdf.html_to_pdf(id_card_html.build(design, look, [card], layout="preview"))


@dataclass(frozen=True)
class _Plan:
    pupil: sources.IdCardPupil
    design: dict
    version: object
    look: school_look.Look
    data: dict
    fingerprint: str
    photo: str | None


def _plans(school, pupils: list[sources.IdCardPupil]) -> list[_Plan]:
    """What each pupil's card would be now. Raises Rejected if a design's expiry date is missing or passed."""
    designs: dict[str, tuple] = {}
    looks: dict[str, school_look.Look] = {}
    today = timezone.localdate()
    plans = []
    for pupil in pupils:
        if pupil.section not in designs:
            design, version = design_for(school, pupil.section, KIND)
            problem = id_card_format.expiry_problem(design["settings"]["expiresOn"], today)
            if problem:
                where = f" ({pupil.section})" if pupil.section else ""
                raise Rejected(f"{problem[:-1]} in the ID card design{where}.")
            designs[pupil.section] = (design, version, design_format.checksum(design))
        design, version, checksum = designs[pupil.section]
        if checksum not in looks:
            looks[checksum] = school_look.school_look(school, design)
        look = looks[checksum]
        settings = design["settings"]
        photo = pupil.passport if settings["photo"] else None
        data = {
            "name": pupil.name,
            "className": pupil.class_name if settings["fields"]["class"] else "",
            "admissionNumber": pupil.admission_number if settings["fields"]["admissionNumber"] else "",
            "studentCode": pupil.student_code if settings["fields"]["studentCode"] else "",
            "section": pupil.section,
            "expiresOn": settings["expiresOn"],
            "photo": photo is not None,
        }
        fingerprint = hashlib.sha256(json.dumps({
            "design": checksum, "look": look.fingerprint, "data": data,
            "photo": hashlib.sha256(photo).hexdigest() if photo else "",
        }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        plans.append(_Plan(
            pupil=pupil, design=design, version=version, look=look, data=data, fingerprint=fingerprint,
            photo=pictures.data_uri(photo, max_side=pictures.pixels_for(_PHOTO_MM)) if photo else None,
        ))
    return plans


def _current(school, student_ids) -> dict[str, list[IssuedDocument]]:
    found: dict[str, list[IssuedDocument]] = {}
    for document in IssuedDocument.objects.filter(school=school, kind=KIND, subject_id__in=list(student_ids)):
        found.setdefault(document.subject_id, []).append(document)
    return found


def pupils_for(membership, *, registration_ids=(), student_ids=()) -> list[sources.IdCardPupil]:
    count = len(registration_ids) + len(student_ids)
    if count == 0:
        raise Rejected("Choose the pupils to print ID cards for.")
    if count > MAX_CARDS:
        raise Rejected(f"At most {MAX_CARDS} ID cards can be made at once. Print a class or two at a time.")
    if len(set(registration_ids)) != len(registration_ids) or len(set(student_ids)) != len(student_ids):
        raise Rejected("A pupil is named twice.")
    return sources.id_card_pupils(membership, registration_ids=registration_ids, student_ids=student_ids)


def check(membership, pupils: list[sources.IdCardPupil]) -> dict:
    """What printing these pupils' cards now would do, without doing it."""
    plans = _plans(membership.school, pupils)
    current = _current(membership.school, [plan.pupil.student_id for plan in plans])
    same = changed = new = 0
    for plan in plans:
        valid = [d for d in current.get(plan.pupil.student_id, []) if d.status == IssuedDocument.Status.VALID]
        if any(d.fingerprint == plan.fingerprint for d in valid):
            same += 1
        elif valid:
            changed += 1
        else:
            new += 1
    return {
        "cards": len(plans),
        "same": same,
        "changed": changed,
        "new": new,
        "withoutPhoto": sum(1 for plan in plans if plan.design["settings"]["photo"] and plan.photo is None),
        "expiresOn": sorted({plan.data["expiresOn"] for plan in plans}),
    }


@dataclass(frozen=True)
class Made:
    data: bytes
    cards: int
    #: Cards issued now (the others were the pupils' current cards already).
    issued: int
    #: Older cards that stopped being valid because of them.
    replaced: int
    without_photo: int
    #: The issued cards, in the order drawn.
    documents: tuple = ()


def _issue(membership, plans: list[_Plan], *, replace: bool, pending: bool) -> tuple[list[IssuedDocument], int, int]:
    """Each pupil's card: their current one when nothing changed, else a new one. Call inside a transaction."""
    school = membership.school
    now = timezone.now()
    current = _current(school, [plan.pupil.student_id for plan in plans])
    documents, issued, ended = [], 0, 0
    for plan in plans:
        theirs = current.get(plan.pupil.student_id, [])
        valid = [d for d in theirs if d.status == IssuedDocument.Status.VALID]
        same = next((d for d in valid if d.fingerprint == plan.fingerprint), None)
        if same is not None and not replace and not pending:
            documents.append(same)
            continue
        number = max((d.subject_version for d in theirs), default=0) + 1
        try:
            with transaction.atomic():
                document = IssuedDocument.objects.create(
                    school=school, kind=KIND, subject_id=plan.pupil.student_id, subject_version=number,
                    design_version=plan.version, design=plan.design, data=plan.data, fingerprint=plan.fingerprint,
                    token=secrets.token_urlsafe(24), initials=initials(plan.pupil.name), session="", term="",
                    status=IssuedDocument.Status.PENDING if pending else IssuedDocument.Status.VALID,
                    issued_for=membership,
                )
        except IntegrityError:  # another request gave this pupil a card at the same moment
            raise Rejected("These ID cards are being made by someone else just now. Try again in a minute.")
        issued += 1
        documents.append(document)
        if not pending:
            ended += _end(valid, IssuedDocument.Status.CANCELLED if replace else IssuedDocument.Status.REPLACED, now)
        school_look.record_signature_use(plan.look, membership=membership, document_id=str(document.id))
    return documents, issued, ended


def _end(documents, status, now) -> int:
    ids = [d.id for d in documents]
    if not ids:
        return 0
    return IssuedDocument.objects.filter(id__in=ids).update(status=status, status_changed_at=now)


def _cards(plans: list[_Plan], documents: list[IssuedDocument]) -> list[id_card_html.Card]:
    return [
        id_card_html.Card(
            name=plan.data["name"], class_name=plan.data["className"], admission_number=plan.data["admissionNumber"],
            student_code=plan.data["studentCode"], valid_until=long_date(plan.data["expiresOn"]), photo=plan.photo,
            qr=pictures.qr_data_uri(check_url(document.token)),
        )
        for plan, document in zip(plans, documents)
    ]


def draw(plans: list[_Plan], documents: list[IssuedDocument], *, layout: str) -> bytes:
    """The PDF of these cards: each design's cards together, in the order the first of each came."""
    groups: dict[str, list[int]] = {}
    for index, plan in enumerate(plans):
        groups.setdefault(design_format.checksum(plan.design), []).append(index)
    cards = _cards(plans, documents)
    htmls = [
        id_card_html.build(plans[indexes[0]].design, plans[indexes[0]].look, [cards[i] for i in indexes], layout=layout)
        for indexes in groups.values()
    ]
    return pdf.htmls_to_pdf(htmls)


def make(membership, pupils: list[sources.IdCardPupil], *, layout: str, replace: bool = False,
         pending: bool = False) -> Made:
    """Issue these pupils' cards and draw them. A lost card's replacement is `replace`; a plastic card ordered from
    SkulGen Print is `pending`. Nothing is issued unless the PDF is made."""
    if layout not in id_card_html.LAYOUTS:
        raise Rejected(f"layout must be one of: {', '.join(id_card_html.LAYOUTS)}.")
    if not pdf.available():
        raise pdf.RendererUnavailable("WeasyPrint is not available")
    plans = _plans(membership.school, pupils)
    with transaction.atomic():
        documents, issued, replaced = _issue(membership, plans, replace=replace, pending=pending)
        data = draw(plans, documents, layout=layout)
    return Made(
        data=data, cards=len(plans), issued=issued, replaced=replaced,
        without_photo=sum(1 for plan in plans if plan.design["settings"]["photo"] and plan.photo is None),
        documents=tuple(documents),
    )


def activate(school, document_ids) -> int:
    """Pending cards become valid (their plastic cards were delivered), and each pupil's other valid cards are
    replaced: the delivered card is the one the pupil carries, even if a paper card was printed while it was on its
    way. Returns how many became valid."""
    now = timezone.now()
    with transaction.atomic():
        pending = list(IssuedDocument.objects.select_for_update().filter(
            school=school, kind=KIND, id__in=list(document_ids), status=IssuedDocument.Status.PENDING,
        ))
        for document in pending:
            IssuedDocument.objects.filter(
                school=school, kind=KIND, subject_id=document.subject_id, status=IssuedDocument.Status.VALID,
            ).update(status=IssuedDocument.Status.REPLACED, status_changed_at=now)
        return IssuedDocument.objects.filter(id__in=[d.id for d in pending]).update(
            status=IssuedDocument.Status.VALID, status_changed_at=now,
        )


def cancel_pending(school, document_ids) -> int:
    """Pending cards that will never be delivered (the order was cancelled, or its files made again) are cancelled."""
    return IssuedDocument.objects.filter(
        school=school, kind=KIND, id__in=list(document_ids), status=IssuedDocument.Status.PENDING,
    ).update(status=IssuedDocument.Status.CANCELLED, status_changed_at=timezone.now())
