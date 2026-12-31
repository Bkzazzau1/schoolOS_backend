"""The proof of a bank transfer for a print order is a private media file (apps/media), owned by the order's payments:
`ownerType` "print_order_payment", `ownerId` the order's id, category "print_payment_proof".

Only whoever may pay for the order adds one, and only while something is left to pay; the owner and the payers see
them. It is not the order itself: the order's own files hold pupils' report cards, and someone who only pays never
sees those.
"""

import uuid

from apps.media.registry import OwnerKind

from . import access, payments
from .constants import PROOF_OWNER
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
