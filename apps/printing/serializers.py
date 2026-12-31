"""Orders as the school sees them. Never the printer's cost (`unit_cost_minor`, `cost_minor`)."""

from . import access, pricing, services, states
from .constants import FilesStatus, State
from .models import PrintFile, PrintOrder, PrintProduct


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
        }
    if order.state in {State.DRAFT, State.AWAITING_APPROVAL}:
        return pricing.school_view(services.current_price(order))
    return None


def _files(order: PrintOrder) -> dict:
    made = []
    if order.files_status == FilesStatus.READY or order.approved_at is not None:
        made = [
            {"id": str(f.id), "classId": f.class_id, "className": f.class_name, "part": f.part, "parts": f.parts,
             "copies": f.copies, "pages": f.pages, "byteSize": f.byte_size}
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
        "createdAt": _when(order.created_at), "approvedAt": _when(order.approved_at),
    }


def _may(order: PrintOrder, membership) -> dict:
    prepare, approve = access.may_prepare(membership), access.may_approve(membership)
    draft = order.state == State.DRAFT
    waiting = order.state == State.AWAITING_APPROVAL
    before = draft or waiting
    return {
        "change": prepare and draft,
        "submit": prepare and draft,
        "returnToDraft": waiting and (prepare or approve),
        "approve": approve and waiting and order.files_status == FilesStatus.READY,
        "cancel": states.school_may_cancel(order) and (approve or (before and prepare)),
    }


def detail(order: PrintOrder, membership) -> dict:
    body = summary(order)
    items = list(order.items.select_related("left_out_by__user"))
    replaced = {item.id for item in services.out_of_date(order)} if order.approved_at is not None else set()
    body.update({
        "options": order.options, "note": order.note,
        "price": _price(order),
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
        "createdBy": _name(order.created_by), "submittedBy": _name(order.submitted_by),
        "submittedAt": _when(order.submitted_at), "approvedBy": _name(order.approved_by),
        "events": [
            {"action": e.action, "from": e.from_state, "to": e.to_state,
             "by": _name(e.actor) or ("SkulGen" if e.staff_user_id or not e.actor_id else ""),
             "at": _when(e.at), "reason": e.reason}
            for e in order.events.select_related("actor__user")
        ],
        "may": _may(order, membership),
    })
    return body
