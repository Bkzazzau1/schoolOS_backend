"""Publishing a design: checking its draft, freezing a new version and sending it to every device."""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from apps.sync import records
from apps.sync.models import SyncRecord

from . import checks, format as design_format
from .constants import DESIGN, PUBLISHED_DESIGN
from .models import SchoolDesignVersion


class NotReady(Exception):
    def __init__(self, problems: list[checks.Problem]):
        super().__init__("This design is not ready to publish.")
        self.problems = problems


class NoDraft(Exception):
    pass


@dataclass(frozen=True)
class Published:
    version: SchoolDesignVersion
    #: False when the draft was the same as the newest version, so nothing new was made.
    created: bool


def draft(school, design_id: str) -> dict | None:
    record = SyncRecord.objects.filter(school=school, entity_type=DESIGN, entity_id=design_id, deleted=False).first()
    return record.payload if record else None


def check(school, design_id: str) -> list[checks.Problem]:
    """What stops this design's draft from being published now. Raises NoDraft if there is no draft."""
    payload = draft(school, design_id)
    if payload is None:
        raise NoDraft
    document = design_format.normalize(payload.get("design"), product=payload.get("product"))
    return checks.problems(school, document, section=payload.get("section"))


def publish(membership, design_id: str) -> Published:
    """The draft becomes this design's newest version, unless it is the same as the newest already.

    Two owners pressing publish at once make one version each, in turn: the draft's record is locked while its next
    number is chosen.
    """
    school = membership.school
    with transaction.atomic():
        record = (
            SyncRecord.objects.select_for_update()
            .filter(school=school, entity_type=DESIGN, entity_id=design_id, deleted=False)
            .first()
        )
        if record is None:
            raise NoDraft
        payload = record.payload
        document = design_format.normalize(payload.get("design"), product=payload.get("product"))
        section = payload.get("section")
        problems = checks.problems(school, document, section=section)
        if problems:
            raise NotReady(problems)

        digest = design_format.checksum(document)
        newest = SchoolDesignVersion.objects.filter(school=school, design_id=design_id).order_by("-number").first()
        if newest is not None and newest.checksum == digest:
            return Published(newest, created=False)

        version = SchoolDesignVersion.objects.create(
            school=school,
            design_id=design_id,
            product=document["product"],
            section=section or "",
            number=(newest.number + 1) if newest else 1,
            design=document,
            checksum=digest,
            published_by=membership,
            published_at=timezone.now(),
        )
        records.write(school, PUBLISHED_DESIGN, design_id, published_payload(version), by=membership)
    return Published(version, created=True)


def published_payload(version: SchoolDesignVersion) -> dict:
    """What a device receives: enough to print offline exactly as the server does."""
    return {
        "designId": version.design_id,
        "product": version.product,
        "section": version.section or None,
        "version": version.number,
        "design": version.design,
        "checksum": version.checksum,
        "publishedByMembershipId": str(version.published_by_id),
        "publishedAt": version.published_at.isoformat(),
    }
