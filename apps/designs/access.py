"""Whether someone may use SkulGen Print, as the owner set it up in Access & Activities (apps/access).

The owner and the administrator each have a SkulGen Print screen (`owner.printing`, `administrator.printing`). The
owner may take the administrator's away, and then the designs are closed to that person here, whatever the app shows:
hiding a menu item is only a convenience. The principal only looks at designs and has no Print screen of its own, so
there is nothing to check for that role beyond its role. Reading the brand kit is not Print work: every printed
document needs it, so it stays open to the whole school.
"""

from rest_framework.exceptions import PermissionDenied

from apps.access.services import has_activity
from apps.core.permissions import require_membership

#: The access activity each role needs for SkulGen Print.
PRINT_ACTIVITY = {"proprietor": "owner.printing", "administrator": "administrator.printing"}

_REMEMBERED = "_designs_uses_print"


def uses_print(membership) -> bool:
    key = PRINT_ACTIVITY.get(membership.role)
    if key is None:
        return True
    if not hasattr(membership, _REMEMBERED):  # read once a request, however many records it touches
        setattr(membership, _REMEMBERED, has_activity(membership, key))
    return getattr(membership, _REMEMBERED)


def require_print(request, school_id, roles):
    """The acting membership if it holds one of `roles` and may use SkulGen Print, otherwise a 403."""
    membership = require_membership(
        request.user, school_id, roles=roles, membership_id=request.query_params.get("membership")
    )
    if not uses_print(membership):
        raise PermissionDenied("SkulGen Print is not available to you.")
    return membership
