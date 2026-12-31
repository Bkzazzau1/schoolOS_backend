"""Who may do what with orders (print.md 8).

- The owner: everything.
- The administrator: prepares orders and follows them; approves one only with the duty the owner gives in Jobs &
  Delegation (`printing.approve`).
- The principal: prepares orders only with the duty `printing.order`.
- Anyone else: nothing here. (Paying, with its own duty, comes with payments.)

The owner and the administrator also need their SkulGen Print screen (`owner.printing`, `administrator.printing`):
when the owner takes the administrator's away, orders close to them too, whatever the app shows. And no school orders
anything until SkulGen turns printing on for it (`PrintSchoolSetting.enabled`, off by default).
"""

from rest_framework.exceptions import APIException, PermissionDenied

from apps.access.services import has_activity
from apps.core.permissions import require_membership
from apps.owner.jobs.access import has_duty
from apps.schools.models import Role

from .constants import APPROVE_DUTY, ORDER_DUTY
from .models import PrintSchoolSetting

ORDER_ROLES = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL})
_SCREEN = {Role.PROPRIETOR: "owner.printing", Role.ADMINISTRATOR: "administrator.printing"}
_REMEMBERED = "_printing_screen"


class PrintNotOpen(APIException):
    status_code = 403
    default_code = "print_not_open"

    def __init__(self):
        super().__init__({"code": "print_not_open", "message": "SkulGen Print orders are not open for your school yet."})


def _has_screen(membership) -> bool:
    key = _SCREEN.get(membership.role)
    if key is None:
        return False
    if not hasattr(membership, _REMEMBERED):
        setattr(membership, _REMEMBERED, has_activity(membership, key))
    return getattr(membership, _REMEMBERED)


def may_prepare(membership) -> bool:
    if membership.role in _SCREEN:
        return _has_screen(membership)
    return membership.role == Role.PRINCIPAL and has_duty(membership, ORDER_DUTY)


def may_approve(membership) -> bool:
    if membership.role == Role.PROPRIETOR:
        return _has_screen(membership)
    return membership.role == Role.ADMINISTRATOR and _has_screen(membership) and has_duty(membership, APPROVE_DUTY)


def may_see(membership) -> bool:
    return may_prepare(membership) or may_approve(membership)


def enabled(school) -> bool:
    return PrintSchoolSetting.objects.filter(school=school, enabled=True).exists()


def require(request, school_id):
    """The acting membership, if it may see this school's orders and the school may order; otherwise a 403."""
    membership = require_membership(
        request.user, school_id, roles=ORDER_ROLES, membership_id=request.query_params.get("membership")
    )
    if not may_see(membership):
        raise PermissionDenied("SkulGen Print orders are not available to you.")
    if not enabled(membership.school):
        raise PrintNotOpen()
    return membership
