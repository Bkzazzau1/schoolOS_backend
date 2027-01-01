"""The proof of a bank transfer for a print order is a private media file (apps/media), owned by the order's payments:
`ownerType` "print_order_payment", `ownerId` the order's id, category "print_payment_proof".

Only whoever may pay for the order adds one, and only while something is left to pay; the owner and the payers see
them. It is not the order itself: the order's own files hold pupils' report cards, and someone who only pays never
sees those.

A photo sent with a problem the school reports is another: `ownerType` "print_order_problem", category
"print_problem_photo". Whoever may report the problem adds it, while the order may have one reported (sent out or
delivered, with no problem open); they see it, and SkulGen staff open it in the console. The printer never does.
"""

import uuid

from apps.media.registry import OwnerKind

from . import access, payments
from .constants import PROBLEM_PHOTO_OWNER, PROOF_OWNER, DisputeStatus, State
from .models import PrintOrder


def _order(school, order_id: str) -> PrintOrder | None:
    try:
        return PrintOrder.objects.filter(school=school, id=uuid.UUID(str(order_id))).first()
    except ValueError:
        return None


def exists(school, order_id: str) -> bool:
    return _order(school, order_id) is not None


def can_view(membership, order_id: str) -> bool:
    order = _order(membership.school, order_id)
    return (
        order is not None and access.enabled(membership.school)
        and (access.may_pay(membership) or access.may_approve(membership)) and access.sees_order(membership, order)
    )


def can_contribute(membership, order_id: str) -> bool:
    order = _order(membership.school, order_id)
    return (
        order is not None and access.enabled(membership.school) and access.may_pay(membership)
        and access.sees_order(membership, order) and payments.blocked(order) == ""
    )


def can_manage(membership, order_id: str, uploaded_by: str | None) -> bool:
    """Nobody takes a proof away: once sent it is the record SkulGen checked, and one never sent does no harm."""
    return False


owner_kind = OwnerKind(
    key=PROOF_OWNER, exists=exists, can_view=can_view, can_contribute=can_contribute, can_manage=can_manage
)


def _follows(membership, order_id: str):
    order = _order(membership.school, order_id)
    if order is None or not access.enabled(membership.school) or not access.may_see_contents(membership):
        return None
    return order if access.sees_order(membership, order) else None


def problem_can_view(membership, order_id: str) -> bool:
    return _follows(membership, order_id) is not None


def problem_can_contribute(membership, order_id: str) -> bool:
    order = _follows(membership, order_id)
    return (
        order is not None and order.state in (State.DISPATCHED, State.DELIVERED)
        and not order.disputes.filter(status=DisputeStatus.OPEN).exists()
    )


problem_owner_kind = OwnerKind(
    key=PROBLEM_PHOTO_OWNER, exists=exists, can_view=problem_can_view, can_contribute=problem_can_contribute,
    can_manage=can_manage,
)
