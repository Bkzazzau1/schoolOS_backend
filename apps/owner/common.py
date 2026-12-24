from typing import Any

from apps.core.errors import Rejected
from apps.core.validation import choice

PENDING = "pendingActivation"
ACTIVE = "active"
REVOKED = "revoked"


def resolve_status(payload: dict, existing: dict[str, Any] | None) -> str:
    """The status an owner's record may take.

    The owner can leave a grant waiting for the person to activate their
    account, or revoke it. Only the server makes a grant active, when the
    person's account is linked. The app echoes 'active' back when it edits a
    record that already is, and that is accepted only if it really is.
    """
    status = choice(payload.get("status"), {PENDING, ACTIVE, REVOKED}, "status")
    if status == ACTIVE and (existing or {}).get("status") != ACTIVE:
        raise Rejected("Only activating the person's account can make this active.")
    return status


def grant_status_and_link(school, staff_id: str | None, status: str, existing: dict[str, Any] | None, *,
                          staff_field: str) -> tuple[str, str | None]:
    """The status and account link of an owner's grant (a job, payroll authority) to a staff record. The link is
    never taken from the app.

    A grant to someone whose login is already linked to their staff record is active at once, tied to that login:
    otherwise it would wait for an invitation they accepted long ago (apps/invitations/accept.py activates grants
    given before the person had a login; apps/invitations/unlink.py revokes them when the login goes). A revoked
    grant stays revoked, and a grant moved to another staff record does not keep the first person's login.
    """
    existing = existing or {}
    moved = bool(existing) and (existing.get(staff_field) or None) != (staff_id or None)
    kept = None if moved else existing.get("membershipId")
    if status == REVOKED:
        return status, kept
    if staff_id:
        from apps.invitations.models import StaffLink

        link = StaffLink.objects.filter(school=school, staff_id=staff_id, membership__is_active=True).first()
        if link is not None:
            return ACTIVE, str(link.membership_id)
    if moved or (status == ACTIVE and not kept):
        return PENDING, None
    return status, kept
