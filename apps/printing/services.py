"""Making and following an order, up to its approval (print.md 6, step 6). Payment, printers and delivery come later
and move the order through states.py the same way.

1. The school chooses a product, a term and classes, and its options (`create`, `change`). The server counts the
   pupils, checks them (checks.py) and prices the order (pricing.py).
2. Each problem is fixed or the pupil left out on purpose (`leave_out`, `include`, `check`).
3. Sending it for approval makes the files the printer will print (`submit`, then jobs.py): each class's frozen
   report card copies in one file. The school opens the real files before approving.
4. The owner (or whoever the owner gave `printing.approve`) approves it (`approve`): the price is copied onto the
   order and the files are final. Results or designs changed later do not change them. The school's package for the
   term covers what it can first, and only the extra is charged (packages.py).
5. Then it is paid for (payments.py). Once anything is paid, only SkulGen cancels it, so the money can be returned.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.core.errors import Rejected
from apps.core.validation import integer, text

from . import access, checks, jobs, packages, pricing, reprints, sheet_orders, sources, states, timing
from .constants import (
    MAX_CLASSES, MAX_NOTE, MAX_REASON, MAX_REQUEST_ID, PROBLEMS, FilesStatus, PaymentMethod, PaymentStatus,
    ProductKind, State,
)
from .models import PrintOrder, PrintProduct, PrintSchoolSetting


class Refused(Rejected):
    """A refusal the app can act on by its code (not_ready, no_price, files_out_of_date, price_changed)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def naira(minor: int) -> str:
    whole, kobo = divmod(int(minor), 100)
    return f"₦{whole:,}" + (f".{kobo:02d}" if kobo else "")


def locked(school, order_id) -> PrintOrder:
    try:
        return PrintOrder.objects.select_for_update().select_related("product", "school").get(school=school, id=order_id)
    except (PrintOrder.DoesNotExist, ValueError):
        raise NotFound("There is no such order here.")


def _prepare_or_refuse(membership):
    if not access.may_prepare(membership):
        raise PermissionDenied("You may follow this school's print orders, but not prepare them.")


def _draft(order: PrintOrder):
    if order.state != State.DRAFT:
        raise Rejected("Only a draft order can be changed. Return it to draft first.")


def _class_ids(body) -> list[str]:
    value = body.get("classIds")
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise Rejected("classIds must be a list of class ids.")
    unique = list(dict.fromkeys(v.strip() for v in value))
    if not unique:
        raise Rejected("Choose at least one class.")
    if len(unique) > MAX_CLASSES:
        raise Rejected(f"An order can have at most {MAX_CLASSES} classes.")
    return unique


def _rush(body, default: bool) -> bool:
    if "rush" not in body:
        return default
    if not isinstance(body["rush"], bool):
        raise Rejected("rush must be true or false.")
    return body["rush"]


def _product(body) -> PrintProduct:
    product = PrintProduct.objects.filter(code=text(body, "product", max_len=40), is_active=True).first()
    if product is None:
        raise Rejected("There is no such product.")
    return product


@transaction.atomic
def create(membership, body: dict) -> tuple[PrintOrder, bool]:
    """A new draft, or the one this request already made (tapping twice makes one order)."""
    _prepare_or_refuse(membership)
    request_id = text(body, "requestId", max_len=MAX_REQUEST_ID)
    setting = PrintSchoolSetting.objects.select_for_update().get(school=membership.school)
    earlier = PrintOrder.objects.filter(school=membership.school, request_id=request_id).first()
    if earlier is not None:
        if earlier.created_by_id != membership.id:
            raise Rejected("That request was used for another order.")
        return earlier, False
    product = _product(body)
    options = pricing.options_for(product, body.get("options"))
    if sheet_orders.is_sheets(product):
        what = sheet_orders.fields(body, product)
    else:
        what = {"term_id": text(body, "termId", max_len=128),
                "classes": [{"id": class_id, "name": ""} for class_id in _class_ids(body)]}
    order = PrintOrder.objects.create(
        school=membership.school, reference=f"PR-{setting.next_number:05d}", product=product, options=options,
        options_key=pricing.options_key(options), rush=_rush(body, False),
        note=text(body, "note", max_len=MAX_NOTE, required=False), request_id=request_id, created_by=membership,
        **what,
    )
    setting.next_number += 1
    setting.save(update_fields=["next_number"])
    checks.refresh(order, membership)
    states.record(order, "created", actor=membership)
    return order, True


@transaction.atomic
def change(membership, order_id, body: dict) -> PrintOrder:
    """Change a draft's classes, options, rush or note (and an exam sheet order's choices); it is checked again."""
    order = locked(membership.school, order_id)
    _prepare_or_refuse(membership)
    _draft(order)
    if order.reprint_of_id is not None:
        raise Rejected("A reprint keeps the classes and choices of the order it reprints. Cancel it and make another "
                       "to change it.")
    if sheet_orders.is_sheets(order.product):
        sheet_orders.change(order, body)
    elif "classIds" in body:
        order.classes = [{"id": class_id, "name": ""} for class_id in _class_ids(body)]
    if "options" in body:
        order.options = pricing.options_for(order.product, body["options"])
        order.options_key = pricing.options_key(order.options)
    order.rush = _rush(body, order.rush)
    if "note" in body:
        order.note = text(body, "note", max_len=MAX_NOTE, required=False)
    order.save()
    checks.refresh(order, membership)
    states.record(order, "changed", actor=membership)
    return order


@transaction.atomic
def check(membership, order_id) -> PrintOrder:
    order = locked(membership.school, order_id)
    _prepare_or_refuse(membership)
    _draft(order)
    checks.refresh(order, membership)
    states.record(order, "checked", actor=membership, detail={"problems": len(checks.unresolved(order))})
    return order


def _item(order: PrintOrder, body: dict):
    student_id = text(body, "studentId", max_len=64)
    item = order.items.filter(student_id=student_id).first()
    if item is None:
        raise Rejected("That pupil is not in this order.")
    return item


@transaction.atomic
def leave_out(membership, order_id, body: dict) -> PrintOrder:
    """Leave a pupil out on purpose, saying why."""
    order = locked(membership.school, order_id)
    _prepare_or_refuse(membership)
    _draft(order)
    item = _item(order, body)
    reason = text(body, "reason", max_len=MAX_REASON, required=False)
    if not reason:
        raise Rejected("Say why this pupil is left out.")
    item.left_out, item.left_out_reason, item.left_out_by, item.left_out_at = True, reason, membership, timezone.now()
    item.save(update_fields=["left_out", "left_out_reason", "left_out_by", "left_out_at"])
    order.quantity = checks.count(order)
    order.save(update_fields=["quantity", "updated_at"])
    states.record(order, "left_out", actor=membership, reason=reason,
                  detail={"studentId": item.student_id, "name": item.student_name})
    return order


@transaction.atomic
def include(membership, order_id, body: dict) -> PrintOrder:
    """Put a pupil left out back in."""
    order = locked(membership.school, order_id)
    _prepare_or_refuse(membership)
    _draft(order)
    item = _item(order, body)
    item.left_out, item.left_out_reason, item.left_out_by, item.left_out_at = False, "", None, None
    item.save(update_fields=["left_out", "left_out_reason", "left_out_by", "left_out_at"])
    order.quantity = checks.count(order)
    order.save(update_fields=["quantity", "updated_at"])
    states.record(order, "included", actor=membership, detail={"studentId": item.student_id, "name": item.student_name})
    return order


def current_price(order: PrintOrder, *, lock: bool = False) -> pricing.Price | None:
    """What the order costs now, the school's package for its term used first. `lock` holds the package until the
    transaction ends, so two approvals cannot both use the last of it."""
    if reprints.is_free(order):
        return pricing.price(order.product, order.options_key, order.quantity, rush=order.rush, free=True)
    package, included = packages.covers(order, lock=lock)
    return pricing.price(order.product, order.options_key, order.quantity, rush=order.rush,
                         discount_minor=order.discount_minor, included=included, package=package)


@transaction.atomic
def submit(membership, order_id) -> PrintOrder:
    """Send the draft for approval: it is checked once more, then its files are made in the background."""
    order = locked(membership.school, order_id)
    _prepare_or_refuse(membership)
    _draft(order)
    checks.refresh(order, membership)
    waiting = checks.unresolved(order)
    if waiting:
        raise Refused("not_ready", f"{len(waiting)} pupil(s) still have a problem. Fix each one, or leave them out.")
    if order.quantity < max(1, order.product.minimum_quantity):
        raise Refused("not_ready", f"An order of {order.product.name.lower()} needs at least "
                                   f"{max(1, order.product.minimum_quantity)}.")
    if current_price(order) is None:
        raise Refused("no_price", f"There is no price for {order.quantity} yet. Ask SkulGen.")
    order.files_round += 1
    order.files_status, order.files_error = FilesStatus.MAKING, ""
    order.submitted_by, order.submitted_at = membership, timezone.now()
    order.save(update_fields=["files_round", "files_status", "files_error", "submitted_by", "submitted_at", "updated_at"])
    states.move(order, State.AWAITING_APPROVAL, by=states.SCHOOL, action="submitted", actor=membership,
                detail={"quantity": order.quantity, "round": order.files_round})
    jobs.enqueue(order)
    return order


@transaction.atomic
def return_to_draft(membership, order_id, body: dict) -> PrintOrder:
    """Take an order waiting for approval back to draft, to change it. Its files are made again when it is sent."""
    order = locked(membership.school, order_id)
    if not access.may_see_contents(membership):
        raise PermissionDenied("Only whoever prepares or approves print orders takes one back to draft.")
    states.move(order, State.DRAFT, by=states.SCHOOL, action="returned", actor=membership,
                reason=text(body, "reason", max_len=MAX_REASON, required=False))
    order.files_status, order.files_error = FilesStatus.NONE, ""
    order.save(update_fields=["files_status", "files_error", "updated_at"])
    return order


def out_of_date(order: PrintOrder) -> list:
    """Pupils whose printed copy is no longer the school's current card (it was reopened for correction, say). A
    plastic ID card is current while it waits to be delivered ("pending") and once it is ("valid")."""
    items = [item for item in checks.printed(order) if item.issued_document_id]
    statuses = sources.copy_statuses(order.school, [item.issued_document_id for item in items])
    current = {"pending", "valid"} if order.product.kind == ProductKind.ID_CARD else {"valid"}
    return [item for item in items if statuses.get(item.issued_document_id) not in current]


@transaction.atomic
def approve(membership, order_id, body: dict) -> PrintOrder:
    """Approve the files and the price the person saw. The price is copied onto the order."""
    order = locked(membership.school, order_id)
    if not access.may_approve(membership):
        raise PermissionDenied("Only the owner, or someone the owner allowed, approves print orders.")
    if order.state != State.AWAITING_APPROVAL:
        raise Rejected("Only an order waiting for approval can be approved.")
    if order.files_status != FilesStatus.READY:
        raise Refused("not_ready", "The files are not ready yet. Check them before approving.")
    expected = integer(body, "expectedTotalMinor", minimum=0, maximum=10**13)
    changed = out_of_date(order)
    if changed:
        names = ", ".join(item.student_name for item in changed[:3])
        what = "ID card(s) were cancelled" if order.product.kind == ProductKind.ID_CARD else "report card(s) changed"
        raise Refused("files_out_of_date", f"{len(changed)} {what} after the files were made "
                                           f"({names}). Return the order to draft and send it again.")
    found = current_price(order, lock=True)
    if found is None:
        raise Refused("no_price", f"There is no price for {order.quantity} yet. Ask SkulGen.")
    if found.total_minor != expected:
        raise Refused("price_changed", f"The price is now {naira(found.total_minor)}. Look at it again, then approve.")
    order.price_band, order.currency = found.band, found.currency
    order.unit_price_minor, order.setup_minor, order.delivery_minor = found.unit_price_minor, found.setup_minor, found.delivery_minor
    order.rush_minor, order.total_minor = found.rush_minor, found.total_minor
    order.deposit_percent, order.deposit_minor, order.cost_minor = found.deposit_percent, found.deposit_minor, found.cost_minor
    order.prices_placeholder = found.placeholder
    order.package, order.included_quantity = found.package, found.included_quantity
    order.approved_by, order.approved_at = membership, timezone.now()
    order.save()
    states.move(order, State.AWAITING_PAYMENT, by=states.SCHOOL, action="approved", actor=membership,
                detail={"totalMinor": found.total_minor, "placeholder": found.placeholder,
                        "includedQuantity": found.included_quantity, "afterDeadline": timing.after_deadline(order)})
    # Nothing due before printing (a free order), or a payment that arrived before the approval was taken back
    # and given again: confirmed at once.
    states.confirm_if_paid(order)
    return order


@transaction.atomic
def cancel(membership, order_id, body: dict) -> PrintOrder:
    """Cancel, saying why. Before approval, whoever prepares orders may; after it, only whoever may approve; once
    printing has started, only SkulGen."""
    order = locked(membership.school, order_id)
    reason = text(body, "reason", max_len=MAX_REASON, required=False)
    if not reason:
        raise Rejected("Say why the order is cancelled.")
    before_approval = order.state in {State.DRAFT, State.AWAITING_APPROVAL}
    if not (access.may_approve(membership) or (before_approval and access.may_prepare(membership))):
        raise PermissionDenied("Only the owner, or someone the owner allowed, cancels an approved order.")
    if not states.school_may_cancel(order):
        raise Rejected("This order can no longer be cancelled from the school. Ask SkulGen.")
    if order.paid_minor > 0 or order.payments.filter(status=PaymentStatus.AWAITING_CHECK).exists():
        raise Refused("paid", "Money has been paid towards this order. Ask SkulGen to cancel it, so the money can be "
                              "returned.")
    # A checkout left open and paid after all still counts, and SkulGen returns it (payments._credit).
    order.payments.filter(method=PaymentMethod.PAYSTACK, status__in=(PaymentStatus.INITIALIZED, PaymentStatus.PENDING)) \
        .update(status=PaymentStatus.CANCELLED, failure_message="Cancelled: the order was cancelled.",
                updated_at=timezone.now())
    states.move(order, State.CANCELLED, by=states.SCHOOL, action="cancelled", actor=membership, reason=reason)
    return order


def problem_messages(codes) -> list[dict]:
    return [{"code": code, "message": PROBLEMS.get(code, code)} for code in codes]
