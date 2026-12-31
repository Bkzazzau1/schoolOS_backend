"""Who may do what with orders (print.md 8).

- The owner: everything.
- The administrator: prepares orders and follows them; approves one only with the duty the owner gives in Jobs &
  Delegation (`printing.approve`).
- The principal: prepares orders only with the duty `printing.order`.
- Paying: the owner; an administrator or the finance officer (the accountant) only with `printing.pay`. Someone who
  only pays sees approved orders and their payments, never the pupils or the files.
- Anyone else: nothing here.

The owner and the administrator also need their SkulGen Print screen (`owner.printing`, `administrator.printing`):
when the owner takes the administrator's away, orders close to them too, whatever the app shows. And no school orders
anything until SkulGen turns printing on for it (`PrintSchoolSetting.enabled`, off by default).
"""

from rest_framework.exceptions import APIException, PermissionDenied

from apps.access.services import has_activity
from apps.core.permissions import require_membership
from apps.owner.jobs import campus
from apps.owner.jobs.access import has_duty
from apps.schools.models import Role

from . import sources
from .constants import APPROVE_DUTY, ORDER_DUTY, PAY_DUTY
from .models import PrintSchoolSetting

ORDER_ROLES = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR, Role.PRINCIPAL, Role.ACCOUNTANT})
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


def may_pay(membership) -> bool:
    if membership.role == Role.PROPRIETOR:
        return _has_screen(membership)
    if membership.role == Role.ADMINISTRATOR:
        return _has_screen(membership) and has_duty(membership, PAY_DUTY)
    return membership.role == Role.ACCOUNTANT and has_duty(membership, PAY_DUTY)


def may_see_contents(membership) -> bool:
    """The pupils in an order and its files (report cards): whoever prepares or approves orders."""
    return may_prepare(membership) or may_approve(membership)


def may_see(membership) -> bool:
    return may_see_contents(membership) or may_pay(membership)


def sees_order(membership, order) -> bool:
    """Whoever prepares or approves sees an order only when they see every report card in it (a principal, or
    someone the owner limited to one campus). Someone who only pays sees approved orders for classes on their
    campus."""
    class_ids = [chosen["id"] for chosen in order.classes]
    if may_see_contents(membership):
        return sources.sees_classes(membership, class_ids)
    return (
        may_pay(membership) and order.approved_at is not None
        and all(campus.sees_class_id(membership, class_id) for class_id in class_ids)
    )


def require_staff(user) -> None:
    """SkulGen's own staff (the console). A partner printer's login never is."""
    if user is None or not user.is_active or not user.is_staff:
        raise PermissionDenied("Only SkulGen staff do this.")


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
