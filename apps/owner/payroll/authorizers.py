from typing import Any

from apps.core.errors import Rejected
from apps.core.validation import string_list, text
from apps.schools.models import Role
from apps.sync.registry import EntityHandler, MutationContext

from ..common import REVOKED, grant_status_and_link, resolve_status
from .constants import AUTHORITIES


class AuthorizerHandler(EntityHandler):
    """Who the owner has authorized to prepare, approve or release payroll, or
    to approve new staff.

    This is what gives a person real power, so the app cannot make one active
    or link it to an account itself: `status: active` and `membershipId` are
    set only by the server: at once for a staff member who already has a login,
    or when they link one. Records cannot
    be deleted, only revoked, so the trail of who was authorized stays.
    """

    entity_type = "owner_payroll_authorizer"
    roles = frozenset({Role.PROPRIETOR})

    def clean(self, ctx: MutationContext) -> dict[str, Any]:
        p = ctx.payload
        existing = ctx.existing or {}
        if text(p, "staffId", max_len=128) != ctx.entity_id:
            raise Rejected("staffId must match the record.")
        status, linked = grant_status_and_link(
            ctx.membership.school, ctx.entity_id, resolve_status(p, ctx.existing), ctx.existing, staff_field="staffId",
        )
        cleaned = {
            "staffId": ctx.entity_id,
            "name": text(p, "name"),
            "authorities": string_list(p, "authorities", allowed=AUTHORITIES),
            "status": status,
            "membershipId": linked,
            "grantedByMembershipId": str(ctx.membership.id),
            "createdAt": existing.get("createdAt") or ctx.now,
            "updatedAt": ctx.now,
        }
        if status == REVOKED:
            cleaned["revokedByMembershipId"] = str(ctx.membership.id)
        return cleaned

    def visible(self, membership, payload):
        # The owner sees every assignment; a person sees their own.
        if membership.role in self.roles or payload.get("membershipId") == str(membership.id):
            return payload
        return None
