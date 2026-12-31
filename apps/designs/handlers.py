"""A school's designs, as synced records.

- `school_design`: the draft the owner or the administrator edits, offline like anything else. One for the whole
  school a product (entity id "report_card"), and at most one a product for each section ("report_card:primary").
  The principal may look at drafts to preview them.
- `school_design_published`: what devices print from, the latest published version of each design. Only the server
  writes it, when the owner publishes (services.publish); everyone in the school receives it.

Someone the owner limited to one campus works on the designs of that campus's sections only. The school's own
design covers every campus, so they may look at it but not change it.
"""

from typing import Any

from apps.core.errors import Rejected
from apps.owner.jobs import campus
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

from . import format as design_format
from .access import uses_print
from .brand_kit import BrandKitHandler
from .constants import DESIGN, DESIGN_EDITORS, DESIGN_READERS, PUBLISHED_DESIGN, SECTION, SECTION_SEPARATOR
from .format import clean_text


def parse_design_id(design_id: str) -> tuple[str, str | None]:
    """(product, section id or None for the whole school). Raises Rejected for an id that is neither."""
    product, separator, section = str(design_id).partition(SECTION_SEPARATOR)
    if product not in design_format.PRODUCTS or (separator and not section):
        raise Rejected("A design's id is its product, or its product and a section: report_card or report_card:primary.")
    return product, (section or None)


def section_record(school, section_id: str) -> dict | None:
    record = SyncRecord.objects.filter(school=school, entity_type=SECTION, entity_id=section_id, deleted=False).first()
    return record.payload if record else None


def _section_campuses(membership) -> dict[str, str]:
    """Each section of the school and its campus ('' for none), read once a request."""
    name = "_design_section_campuses"
    if not hasattr(membership, name):
        rows = SyncRecord.objects.filter(school_id=membership.school_id, entity_type=SECTION, deleted=False)
        setattr(membership, name, {r.entity_id: (r.payload or {}).get("campusId") or "" for r in rows})
    return getattr(membership, name)


def sees_design(membership, section: str | None) -> bool:
    """Whether this design is within this membership's campus. The school's own design is everyone's to see."""
    if section is None or campus.scope(membership) is None:
        return True
    return campus.sees_campus(membership, _section_campuses(membership).get(section, ""))


def may_change_design(membership, section: str | None) -> bool:
    """Whether this membership's campus (if any) holds this design: the school's own design needs the whole school."""
    if campus.scope(membership) is None:
        return True
    return section is not None and sees_design(membership, section)


class DesignHandler(EntityHandler):
    entity_type = DESIGN
    roles = DESIGN_EDITORS

    def authorize(self, ctx: MutationContext) -> None:
        super().authorize(ctx)
        if not uses_print(ctx.membership):
            raise Rejected("SkulGen Print is not available to you.")
        _product, section = parse_design_id(ctx.entity_id)
        if not may_change_design(ctx.membership, section):
            raise Rejected(
                "You look after one campus only: the school's own design is for every campus."
                if section is None
                else "You look after one campus only, and this section is not on it."
            )

    def visible(self, membership, payload):
        if membership.role not in DESIGN_READERS or not uses_print(membership):
            return None
        return payload if sees_design(membership, payload.get("section")) else None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        product, section = parse_design_id(ctx.entity_id)
        given = ctx.payload
        if given.get("product", product) != product or given.get("section", section) != section:
            raise Rejected("A design's product and section are the ones its id names.")
        if section is not None and section_record(ctx.membership.school, section) is None:
            raise Rejected("Choose a real section of the school.")
        return {
            "product": product,
            "section": section,
            "name": clean_text(given.get("name"), "name", max_len=60, required=False),
            "design": design_format.normalize(given.get("design"), product=product),
            "updatedByMembershipId": str(ctx.membership.id),
            "updatedAt": ctx.now,
        }


class PublishedDesignHandler(EntityHandler):
    """Never written by the app: the owner publishes through services.publish."""

    entity_type = PUBLISHED_DESIGN
    roles = frozenset()

    def authorize(self, ctx: MutationContext) -> None:
        raise Rejected("A published design changes only when the owner publishes a draft.")

    def visible(self, membership, payload):
        return payload if sees_design(membership, payload.get("section")) else None

    def clean(self, ctx: MutationContext) -> dict[str, Any]:  # pragma: no cover - authorize refuses first
        raise Rejected("A published design changes only when the owner publishes a draft.")


HANDLERS = (BrandKitHandler(), DesignHandler(), PublishedDesignHandler())
