"""Paying for an approved order (print.md 7, step 7).

- The deposit (PRINT_DEPOSIT_PERCENT of the total) is due before the order is confirmed, and the rest before it is
  sent out. states.py checks both, whoever moves the order. The school may also pay everything at once.
- Online, through SkulGen's own Paystack account: the server sets the amount from the approved price; Paystack's
  webhook, or the school asking us to check, settles it. The status, amount, currency and reference are checked
  against what we asked for, and the same payment told twice counts once.
- By bank transfer, once SkulGen's account details are set: the school uploads the proof and SkulGen staff accept or
  refuse it (`confirm_transfer`, `reject_transfer`: the console, and `manage.py print_payments` until then).
- SkulGen staff may confirm an order without its deposit, or let it go out before the balance, always saying why
  (`waive`).
- Nobody pays a placeholder price.

Print payments have their own record and their own references ("skp-", "skt-"), so they never touch a subscription
bill (apps/billing/payment_routes.py), and they have nothing to do with school fees.
"""

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.billing.providers import PaymentProviderError, PaystackProvider
from apps.core.errors import Rejected
from apps.core.validation import text
from apps.media.constants import Status as MediaStatus
from apps.media.models import MediaAsset

from . import access, states
from .constants import (
    MAX_NOTE, MAX_REASON, PAYABLE_STATES, PAYSTACK_PREFIX, PROOF_CATEGORY, PROOF_OWNER, PROOF_TYPES, TRANSFER_PREFIX,
    PaymentMethod, PaymentPart, PaymentStatus, State,
)
from .models import PrintOrder, PrintPayment
from .services import Refused, locked

OPEN = (PaymentStatus.INITIALIZED, PaymentStatus.PENDING)

BLOCKED = {
    "not_payable": "This order cannot be paid now.",
    "placeholder_price": "These prices are only examples for now, and nobody pays them. When SkulGen sets the real "
                         "prices, take the approval back and approve the order again.",
    "paid": "Nothing is left to pay on this order.",
    "awaiting_check": "A bank transfer is waiting for SkulGen to check it. Wait for that first.",
}


# -- what is due ----------------------------------------------------------------------------------------------


def online_available() -> bool:
    return bool(settings.PAYSTACK_SECRET_KEY.strip())


def transfer_account() -> dict | None:
    """SkulGen's account for transfers, or None while it is not set (then transfers are not offered)."""
    bank = settings.PRINT_TRANSFER_BANK.strip()
    name = settings.PRINT_TRANSFER_ACCOUNT_NAME.strip()
    number = settings.PRINT_TRANSFER_ACCOUNT_NUMBER.strip()
    if not (bank and name and number):
        return None
    return {"bank": bank, "accountName": name, "accountNumber": number}


def deposit_due(order: PrintOrder) -> int:
    if order.approved_at is None or order.deposit_waived_reason:
        return 0
    return max(0, (order.deposit_minor or 0) - order.paid_minor)


def balance_due(order: PrintOrder) -> int:
    """Everything still owed (SkulGen letting an order go out before it is paid does not mean it is not owed)."""
    if order.approved_at is None:
        return 0
    return max(0, (order.total_minor or 0) - order.paid_minor)


def awaiting_check(order: PrintOrder) -> PrintPayment | None:
    return order.payments.filter(status=PaymentStatus.AWAITING_CHECK).first()


def blocked(order: PrintOrder) -> str:
    """Why the order cannot be paid now (a code of BLOCKED), or "" when it can."""
    if order.approved_at is None or order.state not in PAYABLE_STATES:
        return "not_payable"
    if order.prices_placeholder:
        return "placeholder_price"
    if balance_due(order) <= 0:
        return "paid"
    if awaiting_check(order) is not None:
        return "awaiting_check"
    return ""


def _part(order: PrintOrder, body: dict) -> tuple[str, int]:
    part = body.get("part")
    if part is None:
        part = PaymentPart.DEPOSIT if deposit_due(order) > 0 else PaymentPart.FULL
    if part not in PaymentPart.values:
        raise Rejected("part must be deposit or full.")
    if part == PaymentPart.DEPOSIT:
        if deposit_due(order) <= 0:
            raise Refused("deposit_paid", "The deposit is already paid. Pay what is still due instead.")
        return part, deposit_due(order)
    return part, balance_due(order)


# -- the school pays ------------------------------------------------------------------------------------------


def pay(membership, order_id, body: dict) -> tuple[PrintOrder, PrintPayment]:
    """Start paying: {method: "paystack" | "transfer", part?: "deposit" | "full", proofAssetId?, note?}.

    Paystack: a checkout for exactly what is due (the same one again when tapped twice within
    PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES). A transfer: its proof goes to SkulGen staff to check."""
    method = body.get("method")
    if method not in PaymentMethod.values:
        raise Rejected("method must be paystack or transfer.")
    failure = None
    with transaction.atomic():
        order = locked(membership.school, order_id)
        if not access.may_pay(membership):
            raise PermissionDenied("Only the owner, or someone the owner allowed, pays for print orders.")
        why = blocked(order)
        if why:
            raise Refused(why, BLOCKED[why])
        part, amount = _part(order, body)
        if method == PaymentMethod.TRANSFER:
            payment = _transfer(order, membership, part, amount, body)
        else:
            payment = _reusable(order, part, amount)
            if payment is None:
                # A refusal from Paystack must not undo the payment it marked failed (the record of the try), so it
                # is raised only once that has been saved.
                payment, failure = _checkout(order, membership, part, amount)
    if failure is not None:
        raise failure
    return order, payment


def _cancel_open(order: PrintOrder, why: str) -> None:
    """Close checkouts nobody finished. One paid after all still counts (settle_paystack)."""
    order.payments.filter(method=PaymentMethod.PAYSTACK, status__in=OPEN).update(
        status=PaymentStatus.CANCELLED, failure_message=why, updated_at=timezone.now()
    )


def _reusable(order: PrintOrder, part: str, amount: int) -> PrintPayment | None:
    window = timedelta(minutes=settings.PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES)
    newest = (
        order.payments.select_for_update()
        .filter(method=PaymentMethod.PAYSTACK, status=PaymentStatus.PENDING)
        .order_by("-created_at").first()
    )
    if newest is not None and newest.part == part and newest.amount_minor == amount \
            and timezone.now() - newest.created_at <= window:
        return newest
    _cancel_open(order, "Cancelled: a new payment was started.")
    return None


def _email(membership) -> str:
    return (membership.user.email or "").strip() or (membership.school.official_email or "").strip()


def _checkout(order: PrintOrder, membership, part: str, amount: int) -> tuple[PrintPayment, Refused | None]:
    if not online_available():
        raise Refused("online_unavailable", "Paying online is not switched on yet. SkulGen will tell you when it is.")
    email = _email(membership)
    if not email:
        raise Refused("no_email", "Paystack needs an email address for the receipt. Add one to your account, or the "
                                  "school's email to its profile.")
    payment = PrintPayment.objects.create(
        order=order, reference=f"{PAYSTACK_PREFIX}{uuid.uuid4().hex}", method=PaymentMethod.PAYSTACK, part=part,
        amount_minor=amount, currency=order.currency or "NGN", initiated_by=membership,
    )
    try:
        session = PaystackProvider().initialize_transaction(
            reference=payment.reference, email=email, amount_minor=amount, currency=payment.currency,
            metadata={"skulgenPrintOrderId": str(order.id), "skulgenPrintOrder": order.reference,
                      "schoolId": str(order.school_id), "part": part},
            callback_url=settings.PRINT_PAYSTACK_CALLBACK_URL,
        )
    except PaymentProviderError as problem:
        payment.status, payment.failure_message = PaymentStatus.FAILED, str(problem)[:250]
        payment.save(update_fields=["status", "failure_message", "updated_at"])
        return payment, Refused("paystack_error", str(problem))
    payment.status = PaymentStatus.PENDING
    payment.checkout_url, payment.access_code = session.authorization_url, session.access_code
    payment.save(update_fields=["status", "checkout_url", "access_code", "updated_at"])
    states.record(order, "payment_started", actor=membership,
                  detail={"reference": payment.reference, "method": payment.method, "part": part, "amountMinor": amount})
    return payment, None


def _proof(order: PrintOrder, body: dict) -> MediaAsset:
    raw = text(body, "proofAssetId", max_len=64)
    try:
        asset_id = uuid.UUID(raw)
    except ValueError:
        raise Rejected("There is no such proof for this order. Upload it first.")
    asset = MediaAsset.objects.filter(
        id=asset_id, school=order.school, owner_type=PROOF_OWNER, owner_id=str(order.id), category=PROOF_CATEGORY,
        deleted_at__isnull=True,
    ).first()
    if asset is None:
        raise Rejected("There is no such proof for this order. Upload it first.")
    if asset.status not in (MediaStatus.VERIFIED, MediaStatus.AVAILABLE):
        raise Refused("proof_not_ready", "The proof is still being checked. Try again in a moment.")
    if asset.mime_type not in PROOF_TYPES:
        raise Rejected("Send the proof as a PDF or a photo (JPEG or PNG).")
    if PrintPayment.objects.filter(proof=asset).exists():
        raise Rejected("That proof was already sent with another payment.")
    return asset


def _transfer(order: PrintOrder, membership, part: str, amount: int, body: dict) -> PrintPayment:
    if transfer_account() is None:
        raise Refused("transfer_unavailable", "Paying by bank transfer is not open yet. Pay online, or ask SkulGen.")
    proof = _proof(order, body)
    _cancel_open(order, "Cancelled: a bank transfer was sent instead.")
    payment = PrintPayment.objects.create(
        order=order, reference=f"{TRANSFER_PREFIX}{uuid.uuid4().hex}", method=PaymentMethod.TRANSFER, part=part,
        status=PaymentStatus.AWAITING_CHECK, amount_minor=amount, currency=order.currency or "NGN", proof=proof,
        note=text(body, "note", max_len=MAX_NOTE, required=False), initiated_by=membership,
    )
    states.record(order, "transfer_sent", actor=membership,
                  detail={"reference": payment.reference, "method": payment.method, "part": part, "amountMinor": amount})
    return payment


def check(membership, order_id, payment_id) -> PrintOrder:
    """After the payer comes back from Paystack: ask Paystack, server to server, whether it was paid."""
    if not access.may_pay(membership):
        raise PermissionDenied("Only the owner, or someone the owner allowed, pays for print orders.")
    try:
        payment = PrintPayment.objects.filter(order__school=membership.school, order_id=order_id, id=payment_id).first()
    except (ValueError, TypeError):
        payment = None
    if payment is None:
        raise NotFound("There is no such payment here.")
    if payment.method == PaymentMethod.PAYSTACK and payment.status != PaymentStatus.SUCCEEDED:
        try:
            data = PaystackProvider().verify_transaction(payment.reference)
        except PaymentProviderError as problem:
            raise Refused("paystack_error", str(problem))
        if data.get("status") == "success":
            settle_paystack(payment.reference, data, "verify")
    return PrintOrder.objects.select_related("product").get(pk=payment.order_id)


# -- the money arrives ----------------------------------------------------------------------------------------


def _does_not_match(payment: PrintPayment, data: dict) -> str:
    if data.get("status") != "success":
        return "The payment has not completed."
    if str(data.get("reference") or "") != payment.reference:
        return "The payment reference does not match."
    try:
        amount = int(str(data.get("amount")))
    except ValueError:
        return "The amount paid is not a number."
    if amount != payment.amount_minor:
        return "The amount paid does not match what was asked."
    if str(data.get("currency") or "").upper() != payment.currency.upper():
        return "The currency paid does not match what was asked."
    return ""


def settle_paystack(reference: str, data: dict, source: str) -> bool:
    """Count a Paystack payment, once (apps/billing/payment_routes.py sends the webhook here). False when the reference
    is not one of ours. A payment that does not match what we asked for is never counted: it is marked failed and
    left in the order's history for SkulGen to sort out."""
    if not isinstance(reference, str) or not reference.startswith(PAYSTACK_PREFIX):
        return False
    order_id = (
        PrintPayment.objects.filter(reference=reference, method=PaymentMethod.PAYSTACK)
        .values_list("order_id", flat=True).first()
    )
    if order_id is None:
        return False
    with transaction.atomic():
        # Always the order first, then the payment: the same order pay() locks them in.
        order = PrintOrder.objects.select_for_update().get(pk=order_id)
        payment = PrintPayment.objects.select_for_update().get(reference=reference)
        if payment.status == PaymentStatus.SUCCEEDED or payment.provider_detail.get("refused"):
            return True
        problem = _does_not_match(payment, data)
        if problem:
            payment.status, payment.failure_message = PaymentStatus.FAILED, problem
            payment.provider_detail = {
                "refused": problem, "source": source,
                "seen": {key: str(data.get(key) or "")[:40] for key in ("status", "amount", "currency", "reference")},
            }
            payment.save(update_fields=["status", "failure_message", "provider_detail", "updated_at"])
            states.record(order, "payment_mismatch", reason=problem, detail={"reference": reference, "source": source})
            return True
        payment.status, payment.failure_message = PaymentStatus.SUCCEEDED, ""
        payment.provider_transaction_id = str(data.get("id") or "")[:128]
        payment.provider_detail = {"source": source, "paidAt": data.get("paid_at") or data.get("paidAt"),
                                   "channel": str(data.get("channel") or "")[:40]}
        payment.settled_at = timezone.now()
        payment.save(update_fields=["status", "failure_message", "provider_transaction_id", "provider_detail",
                                    "settled_at", "updated_at"])
        _credit(order, payment, action="paid", actor=payment.initiated_by)
    return True


def _credit(order: PrintOrder, payment: PrintPayment, *, action: str, actor=None, staff_user=None) -> None:
    order.paid_minor += payment.amount_minor
    order.save(update_fields=["paid_minor", "updated_at"])
    detail = {"reference": payment.reference, "method": payment.method, "part": payment.part,
              "amountMinor": payment.amount_minor, "paidMinor": order.paid_minor}
    states.record(order, action, actor=actor, staff_user=staff_user, detail=detail)
    if order.state == State.CANCELLED:
        # Paid on a checkout left open when the order was cancelled: SkulGen returns it.
        states.record(order, "paid_after_cancel", staff_user=staff_user, detail=detail)
    elif order.approved_at is not None and order.paid_minor > (order.total_minor or 0):
        states.record(order, "overpaid", staff_user=staff_user,
                      detail={**detail, "overMinor": order.paid_minor - (order.total_minor or 0)})
    states.confirm_if_paid(order)


# -- the approver takes an approval back ----------------------------------------------------------------------


def withdraw_approval(membership, order_id, body: dict) -> PrintOrder:
    """Take back an approval nothing was paid on: the order waits for approval again, at whatever the price is
    then (how an order approved at placeholder prices gets its real one)."""
    with transaction.atomic():
        order = locked(membership.school, order_id)
        if not access.may_approve(membership):
            raise PermissionDenied("Only the owner, or someone the owner allowed, approves print orders.")
        if order.state != State.AWAITING_PAYMENT:
            raise Rejected("Only an approved order waiting for payment can have its approval taken back.")
        if order.paid_minor > 0 or awaiting_check(order) is not None:
            raise Refused("paid", "Money has been paid towards this order, so its approval stays. Ask SkulGen.")
        _cancel_open(order, "Cancelled: the approval was taken back.")
        # What the school's package covered is free for other orders again, until it is approved once more.
        order.approved_by, order.approved_at = None, None
        order.package, order.included_quantity = None, 0
        order.save(update_fields=["approved_by", "approved_at", "package", "included_quantity", "updated_at"])
        states.move(order, State.AWAITING_APPROVAL, by=states.SCHOOL, action="approval_withdrawn", actor=membership,
                    reason=text(body, "reason", max_len=MAX_REASON, required=False))
    return order


# -- SkulGen staff --------------------------------------------------------------------------------------------


def _staff_or_refuse(user) -> None:
    access.require_staff(user)


def _reason(reason: str) -> str:
    reason = (reason or "").strip()
    if not reason:
        raise Rejected("Say why.")
    return reason[:MAX_REASON]


def _locked_transfer(reference: str) -> tuple[PrintOrder, PrintPayment]:
    order_id = PrintPayment.objects.filter(reference=reference).values_list("order_id", flat=True).first()
    if order_id is None:
        raise NotFound("There is no such payment.")
    order = PrintOrder.objects.select_for_update().get(pk=order_id)
    payment = PrintPayment.objects.select_for_update().get(reference=reference)
    if payment.method != PaymentMethod.TRANSFER or payment.status != PaymentStatus.AWAITING_CHECK:
        raise Rejected("Only a bank transfer waiting to be checked can be accepted or refused.")
    return order, payment


def confirm_transfer(staff_user, reference: str, note: str = "") -> PrintPayment:
    """The money is in SkulGen's account, as the proof says: it counts towards the order."""
    _staff_or_refuse(staff_user)
    with transaction.atomic():
        order, payment = _locked_transfer(reference)
        payment.status, payment.checked_by, payment.check_note = PaymentStatus.SUCCEEDED, staff_user, (note or "")[:300]
        payment.settled_at = timezone.now()
        payment.save(update_fields=["status", "checked_by", "check_note", "settled_at", "updated_at"])
        _credit(order, payment, action="transfer_accepted", staff_user=staff_user)
    return payment


def reject_transfer(staff_user, reference: str, reason: str) -> PrintPayment:
    """The money did not arrive, or not as the proof says. The school sees why, and may pay again."""
    _staff_or_refuse(staff_user)
    reason = _reason(reason)
    with transaction.atomic():
        order, payment = _locked_transfer(reference)
        payment.status, payment.checked_by, payment.check_note = PaymentStatus.REJECTED, staff_user, reason
        payment.save(update_fields=["status", "checked_by", "check_note", "updated_at"])
        states.record(order, "transfer_refused", staff_user=staff_user, reason=reason,
                      detail={"reference": payment.reference, "amountMinor": payment.amount_minor})
    return payment


def waive(staff_user, order_id, which: str, reason: str) -> PrintOrder:
    """Confirm an order without its deposit ("deposit"), or let it go out before the balance is paid ("balance").
    Only for an order approved at a real price; the reason stays on the order and in its history."""
    _staff_or_refuse(staff_user)
    reason = _reason(reason)
    if which not in {"deposit", "balance"}:
        raise Rejected("Choose the deposit or the balance.")
    with transaction.atomic():
        try:
            order = PrintOrder.objects.select_for_update().get(pk=order_id)
        except (PrintOrder.DoesNotExist, ValueError):
            raise NotFound("There is no such order.")
        if order.approved_at is None or order.prices_placeholder:
            raise Rejected("Only an order approved at a real price can go ahead without its payment.")
        if which == "deposit":
            if order.state != State.AWAITING_PAYMENT:
                raise Rejected("Only an order waiting for payment can be confirmed without its deposit.")
            order.deposit_waived_reason = reason
            order.save(update_fields=["deposit_waived_reason", "updated_at"])
            states.move(order, State.CONFIRMED, by=states.STAFF, action="deposit_waived", staff_user=staff_user,
                        reason=reason, detail={"depositDueMinor": max(0, (order.deposit_minor or 0) - order.paid_minor)})
        else:
            if order.state in states.FINAL:
                raise Rejected("This order is closed.")
            if states.balance_settled(order):
                raise Rejected("Nothing is left to let go: the balance is paid, or was already let go.")
            order.balance_waived_reason = reason
            order.save(update_fields=["balance_waived_reason", "updated_at"])
            states.record(order, "balance_waived", staff_user=staff_user, reason=reason,
                          detail={"balanceMinor": balance_due(order)})
    return order
