"""Which staff file is a signed-in person's own.

A staff member is linked to their login by `linkedMembershipId` on their staff
profile. Their own job title and their own salary live on other records (the
staff directory, the salary profile) keyed by the same staff id, which the
office and the owner manage - this is how those records know "this row is
about the person asking" without widening who sees anyone else's.
"""

from apps.sync.models import SyncRecord

from .constants import PROFILE

_CACHE = "_own_staff_ids"


def own_staff_ids(membership) -> frozenset[str]:
    """The staff ids linked to this membership (normally one; none for a parent or student)."""
    cached = getattr(membership, _CACHE, None)
    if cached is None:
        mine = str(membership.id)
        cached = frozenset(
            entity_id
            for entity_id, payload in SyncRecord.objects.filter(
                school_id=membership.school_id, entity_type=PROFILE, deleted=False
            ).values_list("entity_id", "payload")
            if (payload or {}).get("linkedMembershipId") == mine
        )
        setattr(membership, _CACHE, cached)
    return cached
