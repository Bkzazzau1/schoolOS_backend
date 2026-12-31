"""The school's brand kit: what it prints on its documents beyond the colours and the small logo of its appearance
record (apps/structure/appearance.py), which stay where they are.

    {"motto", "address", "phone", "email", "website",
     "marks": [{"id", "kind": "signature" | "stamp", "label", "name", "allowedMembershipIds": [...]}]}

Two kinds of picture belong to it, and neither travels inside the record:

- the print logo, a high-quality copy of the logo for paper (owner type `school_brand_kit`, category `school_logo`);
- the picture of each signature or stamp (owner type `school_brand_mark`, the mark's id as owner id, category
  `brand_mark`). These are private: only the owner, and the people the owner names on that mark, may add, replace,
  see or use them. Every time a file is opened, the media service records who opened it.

The owner writes the record; everyone in the school reads it. Only the owner sees who is named on each mark: anyone
else is told just whether they themselves may use it.
"""

import re
import uuid
from typing import Any

from apps.core.errors import Rejected
from apps.core.validation import is_email
from apps.media.constants import Status
from apps.media.models import MediaAsset
from apps.schools.models import Membership, Role
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

from .constants import (
    BRAND_KIT,
    BRAND_KIT_ID,
    BRAND_MARK,
    BRAND_MARK_CATEGORY,
    MARK_KINDS,
    MARK_USER_ROLES,
    MAX_MARK_USERS,
    MAX_MARKS,
    PRINT_LOGO_CATEGORY,
)
from .format import MARK_ID, clean_text

_PHONE = re.compile(r"^[0-9+()\-/,. ]{5,60}$")
_WEBSITE = re.compile(r"^(https?://)?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(/\S*)?$")


class BrandKitHandler(EntityHandler):
    entity_type = BRAND_KIT
    roles = frozenset({Role.PROPRIETOR})

    def visible(self, membership, payload):
        if membership.role == Role.PROPRIETOR:
            return payload
        mine = str(membership.id)
        marks = [
            {**{k: v for k, v in mark.items() if k != "allowedMembershipIds"}, "mayUse": mine in mark.get("allowedMembershipIds", [])}
            for mark in payload.get("marks", [])
        ]
        return {**payload, "marks": marks}

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        if ctx.entity_id != BRAND_KIT_ID:
            raise Rejected("A school has one brand kit.")
        given = ctx.payload
        phone = clean_text(given.get("phone"), "phone", max_len=60, required=False)
        if phone and not _PHONE.fullmatch(phone):
            raise Rejected("phone may have only numbers, spaces and + - ( ) / , .")
        email = clean_text(given.get("email"), "email", max_len=120, required=False)
        if email and not is_email(email):
            raise Rejected("email is not an email address.")
        website = clean_text(given.get("website"), "website", max_len=120, required=False)
        if website and not _WEBSITE.fullmatch(website):
            raise Rejected("website is not a web address.")
        return {
            "motto": clean_text(given.get("motto"), "motto", max_len=120, required=False),
            "address": clean_text(given.get("address"), "address", max_len=200, required=False, lines=3),
            "phone": phone,
            "email": email,
            "website": website,
            "marks": _marks(ctx.membership.school, given.get("marks", [])),
            "updatedByMembershipId": str(ctx.membership.id),
            "updatedAt": ctx.now,
        }


def _marks(school, value: Any) -> list[dict]:
    if not isinstance(value, list):
        raise Rejected("marks must be a list of signatures and stamps.")
    if len(value) > MAX_MARKS:
        raise Rejected(f"A brand kit has room for at most {MAX_MARKS} signatures and stamps.")
    out, seen = [], set()
    for mark in value:
        if not isinstance(mark, dict):
            raise Rejected("Each mark must be a signature or a stamp.")
        mark_id = mark.get("id")
        if not isinstance(mark_id, str) or not MARK_ID.fullmatch(mark_id):
            raise Rejected("Each mark needs an id of small letters, numbers and dashes.")
        if mark_id in seen:
            raise Rejected("Two marks have the same id.")
        seen.add(mark_id)
        kind = mark.get("kind")
        if kind not in MARK_KINDS:
            raise Rejected("A mark is a signature or a stamp.")
        out.append({
            "id": mark_id,
            "kind": kind,
            "label": clean_text(mark.get("label"), "label", max_len=40),
            "name": clean_text(mark.get("name"), "name", max_len=80, required=False),
            "allowedMembershipIds": _mark_users(school, mark.get("allowedMembershipIds", [])),
        })
    return out


def _mark_users(school, value: Any) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise Rejected("allowedMembershipIds must be a list of people.")
    unique = sorted(set(value))
    if len(unique) > MAX_MARK_USERS:
        raise Rejected(f"At most {MAX_MARK_USERS} people may be named on one signature or stamp.")
    try:
        ids = sorted({str(uuid.UUID(item)) for item in unique})
    except ValueError:
        raise Rejected("Only someone who works at this school may be named on a signature or stamp.") from None
    found = Membership.objects.filter(id__in=ids, school=school, is_active=True, role__in=list(MARK_USER_ROLES)).count()
    if found != len(ids):
        raise Rejected("Only someone who works at this school may be named on a signature or stamp.")
    return ids


# -- reading it ----------------------------------------------------------------------------------------------------


def read(school) -> dict:
    """The school's brand kit, or an empty one."""
    record = SyncRecord.objects.filter(school=school, entity_type=BRAND_KIT, entity_id=BRAND_KIT_ID, deleted=False).first()
    return record.payload if record else {}


def mark(school, mark_id: str) -> dict | None:
    return next((m for m in read(school).get("marks", []) if m.get("id") == mark_id), None)


def may_use_mark(membership, found: dict | None) -> bool:
    """The owner, or someone the owner named on this mark."""
    if found is None:
        return False
    return membership.role == Role.PROPRIETOR or str(membership.id) in found.get("allowedMembershipIds", [])


def _newest(school, owner_type: str, owner_id: str, category: str) -> MediaAsset | None:
    return (
        MediaAsset.objects.filter(
            school=school, owner_type=owner_type, owner_id=owner_id, category=category, status=Status.AVAILABLE
        )
        .order_by("-created_at")
        .first()
    )


def print_logo(school) -> MediaAsset | None:
    """The newest print logo that is ready. Older ones stay as history."""
    return _newest(school, BRAND_KIT, BRAND_KIT_ID, PRINT_LOGO_CATEGORY)


def mark_picture(school, mark_id: str) -> MediaAsset | None:
    """The newest picture of this signature or stamp that is ready."""
    return _newest(school, BRAND_MARK, mark_id, BRAND_MARK_CATEGORY)


# -- the pictures of signatures and stamps, as media owners ---------------------------------------------------------


def _mark_exists(school, mark_id: str) -> bool:
    return mark(school, mark_id) is not None


def _may_use(membership, mark_id: str) -> bool:
    return may_use_mark(membership, mark(membership.school, mark_id))


def _may_manage(membership, mark_id: str, uploaded_by: str | None) -> bool:
    found = mark(membership.school, mark_id)
    if found is None:
        return False
    if membership.role == Role.PROPRIETOR:
        return True
    return may_use_mark(membership, found) and uploaded_by == str(membership.id)


def mark_owner_kind():
    from apps.media.registry import OwnerKind

    return OwnerKind(
        key=BRAND_MARK, exists=_mark_exists, can_view=_may_use, can_contribute=_may_use, can_manage=_may_manage
    )
