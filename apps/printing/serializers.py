"""Orders as the school sees them. Never the printer's cost (`unit_cost_minor`, `cost_minor`), and, to someone who
only pays, never the pupils or the files."""

from . import access, packages, payments, pricing, production, reprints, services, sheet_orders, states, timing
from .constants import DisputeKind, DisputeOutcome, FilesStatus, PaymentMethod, PaymentStatus, State
from .models import PrintFile, PrintOrder, PrintPayment, PrintProduct


#: What passed between SkulGen and its printer: the school sees that it happened, never the printer's words (they may
#: name the printer, and the school buys from SkulGen).
_PRINTER_SIDE = frozenset({"printer_accepted", "printer_declined", "printer_withdrawn", "quality_checked"})


def _name(membership) -> str:
    if membership is None:
        return ""
    user = membership.user
    full = user.get_full_name().strip() if hasattr(user, "get_full_name") else ""
    return full or user.email or ""


def _when(value):
    return value.isoformat() if value else None


def _every_choice(product: PrintProduct) -> list[dict]:
    """Every combination of the product's choices: [{"paper": "standard"}, {"paper": "premium"}]."""
    combinations = [{}]
    for key, spec in (product.options or {}).items():
        combinations = [{**done, key: value} for done in combinations for value in (spec.get("choices") or {})]
    return combinations


def product_json(product: PrintProduct) -> dict:
    options = pricing.options_for(product, {})
    return {
        "code": product.code, "name": product.name, "kind": product.kind, "unit": product.unit,
        "minimumQuantity": product.minimum_quantity, "options": product.options or {},
        # The prices with the default choices, and with every combination of choices (keyed "paper=premium").
        "prices": pricing.list_view(product, pricing.options_key(options)),
        "pricesByOptions": {
            pricing.options_key(chosen): pricing.list_view(product, pricing.options_key(chosen))
            for chosen in _every_choice(product)
        },
    }


def _price(order: PrintOrder) -> dict | None:
    if order.approved_at is not None:
        return {
            "currency": order.currency, "quantity": order.quantity, "unitPriceMinor": order.unit_price_minor,
            "setupMinor": order.setup_minor, "deliveryMinor": order.delivery_minor, "rushMinor": order.rush_minor,
            "discountMinor": order.discount_minor, "totalMinor": order.total_minor,
            "depositPercent": order.deposit_percent, "depositMinor": order.deposit_minor,
            "placeholder": order.prices_placeholder, "final": True,
            "includedQuantity": order.included_quantity,
            "chargedQuantity": 0 if reprints.is_free(order) else order.quantity - order.included_quantity,
            "package": packages.brief(order.package), "free": reprints.is_free(order),
        }
    if order.state in {State.DRAFT, State.AWAITING_APPROVAL}:
        return pricing.school_view(services.current_price(order))
    return None


def _files(order: PrintOrder) -> dict:
    made = []
    if order.files_status == FilesStatus.READY or order.approved_at is not None:
        made = [
            {"id": str(f.id), "classId": f.class_id, "className": f.class_name, "part": f.part, "parts": f.parts,
             "copies": f.copies, "pages": f.pages, "byteSize": f.byte_size,
             # Exam sheets: how many times it is printed, its booklet numbers, and whether it is the pack labels.
             "runs": f.runs, "firstNumber": f.first_serial, "lastNumber": f.last_serial, "contents": f.contents}
            for f in PrintFile.objects.filter(order=order, round=order.files_round)
        ]
    return {"status": order.files_status, "error": order.files_error, "items": made}


def summary(order: PrintOrder) -> dict:
    price = _price(order)
    return {
        "id": str(order.id), "reference": order.reference, "state": order.state,
        "stateLabel": State(order.state).label, "product": order.product.code, "productName": order.product.name,
        "term": {"id": order.term_id, "name": order.term_name, "session": order.session_name},
        "classes": order.classes, "quantity": order.quantity, "rush": order.rush,
        "totalMinor": price["totalMinor"] if price else None, "currency": price["currency"] if price else "",
        "paidMinor": order.paid_minor, "balanceMinor": payments.balance_due(order),
        "createdAt": _when(order.created_at), "approvedAt": _when(order.approved_at),
        "unit": order.product.unit, "sheet": sheet_orders.describe(order), "kind": order.product.kind,
        "isReprint": order.reprint_of_id is not None,
    }


def _may(order: PrintOrder, membership, blocked: str, open_check: bool) -> dict:
    prepare, approve = access.may_prepare(membership), access.may_approve(membership)
    draft = order.state == State.DRAFT
    waiting = order.state == State.AWAITING_APPROVAL
    before = draft or waiting
    unpaid = order.paid_minor == 0 and not open_check
    return {
        "change": prepare and draft and order.reprint_of_id is None,
        # Check again, leave a pupil out, put one back: a reprint too, where "change" is not offered.
        "pupils": prepare and draft,
        "submit": prepare and draft,
        "returnToDraft": waiting and (prepare or approve),
        "approve": approve and waiting and order.files_status == FilesStatus.READY,
        "withdrawApproval": approve and order.state == State.AWAITING_PAYMENT and unpaid,
        "pay": access.may_pay(membership) and not blocked,
        "confirmDelivery": (prepare or approve) and order.state == State.DISPATCHED,
        "reportProblem": (prepare or approve) and order.state in (State.DISPATCHED, State.DELIVERED),
        "cancel": states.school_may_cancel(order) and unpaid and (approve or (before and prepare)),
        "reprint": prepare and reprints.may_reprint(order),
    }


def payment_json(payment: PrintPayment) -> dict:
    is_open = payment.method == PaymentMethod.PAYSTACK and payment.status == PaymentStatus.PENDING
    return {
        "id": str(payment.id), "reference": payment.reference, "method": payment.method, "part": payment.part,
        "status": payment.status, "statusLabel": PaymentStatus(payment.status).label,
        "amountMinor": payment.amount_minor, "currency": payment.currency,
        # The Paystack checkout, while it is still open, so the payer can go back to it.
        "checkoutUrl": payment.checkout_url if is_open else "", "accessCode": payment.access_code if is_open else "",
        "hasProof": payment.proof_id is not None, "note": payment.note,
        # Why SkulGen refused a transfer, or why a payment failed.
        "problem": payment.check_note if payment.status == PaymentStatus.REJECTED else payment.failure_message,
        "by": _name(payment.initiated_by), "createdAt": _when(payment.created_at), "paidAt": _when(payment.settled_at),
    }


def _payment(order: PrintOrder, blocked: str) -> dict:
    account = payments.transfer_account()
    return {
        "paidMinor": order.paid_minor,
        "depositDueMinor": payments.deposit_due(order),
        "balanceMinor": payments.balance_due(order),
        "depositWaived": bool(order.deposit_waived_reason), "balanceWaived": bool(order.balance_waived_reason),
        # How the school may pay, and, when it cannot now, why (payments.BLOCKED).
        "online": payments.online_available(),
        "transfer": {**account, "narration": order.reference} if account else None,
        "blocked": blocked, "blockedMessage": payments.BLOCKED.get(blocked, ""),
        "items": [payment_json(p) for p in order.payments.select_related("initiated_by__user").order_by("-created_at")],
    }


def _delivery(order: PrintOrder) -> dict | None:
    """When it is due out and how it was sent. Never which printer has it: the school buys from SkulGen."""
    job = production.current_job(order)
    if job is None:
        return None
    delivered = order.events.filter(action="delivered").order_by("-at").first()
    return {
        "dueOn": job.due_on.isoformat(), "dispatchedAt": _when(job.dispatched_at), "carrier": job.carrier,
        "tracking": job.tracking, "note": job.dispatch_note, "deliveredAt": _when(delivered.at if delivered else None),
    }


def _problem(order: PrintOrder) -> dict | None:
    dispute = order.disputes.first()
    if dispute is None:
        return None
    return {
        "kind": dispute.kind, "kindLabel": DisputeKind(dispute.kind).label, "description": dispute.description,
        "status": dispute.status, "outcome": dispute.outcome,
        "outcomeLabel": DisputeOutcome(dispute.outcome).label if dispute.outcome else "",
        "resolution": dispute.resolution, "raisedBy": _name(dispute.raised_by), "raisedAt": _when(dispute.raised_at),
        "resolvedAt": _when(dispute.resolved_at), "hasPhoto": dispute.photo_id is not None,
    }


def detail(order: PrintOrder, membership) -> dict:
    body = summary(order)
    blocked = payments.blocked(order)
    open_check = blocked == "awaiting_check" or payments.awaiting_check(order) is not None
    body.update({
        "options": order.options, "note": order.note, "price": _price(order), "payment": _payment(order, blocked),
        "delivery": _delivery(order), "problem": _problem(order), "timing": timing.view(order),
        "reprint": reprints.view(order), "reprints": reprints.reprints_of(order),
        "createdBy": _name(order.created_by), "approvedBy": _name(order.approved_by),
        "may": _may(order, membership, blocked, open_check),
    })
    if not access.may_see_contents(membership):
        # Someone who only pays: the order, its price and its payments. Not the pupils, the files or the history.
        return body
    items = list(order.items.select_related("left_out_by__user"))
    replaced = {item.id for item in services.out_of_date(order)} if order.approved_at is not None else set()
    body.update({
        "check": {
            "problems": sum(1 for item in items if item.problems and not item.left_out),
            "leftOut": sum(1 for item in items if item.left_out),
            "pupils": [
                {"studentId": item.student_id, "name": item.student_name, "admissionNumber": item.admission_number,
                 "classId": item.class_id, "className": item.class_name,
                 "problems": services.problem_messages(item.problems), "leftOut": item.left_out,
                 "leftOutReason": item.left_out_reason, "leftOutBy": _name(item.left_out_by),
                 "copyReplaced": item.id in replaced}
                for item in items
            ],
        },
        "files": _files(order),
        "submittedBy": _name(order.submitted_by), "submittedAt": _when(order.submitted_at),
        "events": [
            {"action": e.action, "from": e.from_state, "to": e.to_state,
             "by": _name(e.actor) or ("SkulGen" if e.staff_user_id or not e.actor_id else ""),
             "at": _when(e.at), "reason": "" if e.action in _PRINTER_SIDE else e.reason}
            for e in order.events.select_related("actor__user")
        ],
    })
    return body
