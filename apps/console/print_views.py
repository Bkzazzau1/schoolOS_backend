"""SkulGen Print from SkulGen's side (print.md 8; step 8): the order board, one order, and the partner printers.

SkulGen staff see everything about an order here, the printer's cost and SkulGen's margin included, and do what only
they may: check bank transfers, let a payment go, give the order to a printer, put it on hold, cancel it, and answer a
problem the school reported. Every action goes through apps/printing, which records who did it and why.
"""

from datetime import date

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.core.errors import Rejected
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError
from apps.printing import checks, delivery, partners, payments, production, reprints, sheet_orders, states, timing
from apps.printing.constants import (
    OPEN_JOB_STATUSES, PHOTO_MAX_BYTES, PROOF_MAX_BYTES, SHEET_NAMED, DisputeOutcome, PaymentStatus, PrinterJobStatus,
    ReprintReason, State,
)
from apps.printing.models import (
    PrintDispute, PrintFileDownload, PrintJob, PrintOrder, PrintPartner, PrintPayment, PrintSchoolSetting,
)
from apps.schools.models import School

#: The board's columns, in the order work moves through them.
_BOARD = [
    State.AWAITING_PAYMENT, State.CONFIRMED, State.ASSIGNED, State.IN_PRODUCTION, State.QUALITY_CHECK,
    State.DISPATCHED, State.DELIVERED, State.DISPUTED, State.ON_HOLD,
]
_TONE = {
    State.DRAFT: "tone-muted", State.AWAITING_APPROVAL: "tone-muted", State.AWAITING_PAYMENT: "tone-warn",
    State.CONFIRMED: "tone-info", State.ASSIGNED: "tone-info", State.IN_PRODUCTION: "tone-info",
    State.QUALITY_CHECK: "tone-info", State.DISPATCHED: "tone-good", State.DELIVERED: "tone-good",
    State.CLOSED: "tone-muted", State.CANCELLED: "tone-muted", State.ON_HOLD: "tone-serious",
    State.DISPUTED: "tone-critical",
}
_FLAGS = {
    "problem": ("Problem reported", "tone-critical"),
    "transfer": ("Transfer to check", "tone-warn"),
    "needs_printer": ("Needs a printer", "tone-warn"),
    "late": ("Late", "tone-critical"),
    "at_risk": ("Due soon", "tone-serious"),
    "unanswered": ("Printer has not answered", "tone-warn"),
    "balance_holds_it": ("Balance unpaid: cannot go out", "tone-serious"),
    "after_deadline": ("Ordered after the term's deadline", "tone-serious"),
    "free_reprint": ("Free reprint: recover the cost from the printer", "tone-info"),
}
_ACTIONS = {
    "created": "Order made", "changed": "Changed", "checked": "Checked again", "left_out": "Pupil left out",
    "included": "Pupil put back", "submitted": "Sent for approval", "returned": "Back to draft",
    "files_made": "Files made", "approved": "Approved", "approval_withdrawn": "Approval taken back",
    "payment_started": "Payment started", "transfer_sent": "Transfer sent", "paid": "Paid",
    "transfer_accepted": "Transfer accepted", "transfer_refused": "Transfer refused",
    "payment_mismatch": "Payment did not match", "confirmed": "Confirmed", "deposit_waived": "Deposit let go",
    "balance_waived": "Balance let go", "assigned": "Given to a printer", "printer_accepted": "Printer accepted",
    "printer_declined": "Printer declined", "printer_withdrawn": "Taken back from the printer",
    "printing_started": "Printing started", "quality_checked": "Quality checked", "dispatched": "Sent out",
    "delivered": "Delivered", "problem_reported": "Problem reported", "problem_resolved": "Problem answered",
    "held": "Put on hold", "released": "Hold released", "cancelled": "Cancelled", "closed": "Closed",
    "money_to_return": "Money to return", "paid_after_cancel": "Paid after it was cancelled",
    "overpaid": "Paid more than the total", "reprint_made": "Reprint made",
}


def _flags(order, job) -> list[dict]:
    return [{"code": code, "label": _FLAGS[code][0], "tone": _FLAGS[code][1]} for code in production.flags(order, job)]


def _row(order) -> dict:
    job = production.current_job(order)
    return {"order": order, "job": job, "tone": _TONE.get(order.state, "tone-muted"), "flags": _flags(order, job),
            "label": State(order.state).label}


@staff_member_required
def print_board(request):
    if request.method == "POST" and request.POST.get("action") == "timing":
        _save_timing(request)
        return redirect(reverse("console:print_board"))
    if request.method == "POST":
        school_id = request.POST.get("school_id", "")
        school = School.objects.filter(id=school_id).first() if _is_uuid(school_id) else None
        if school is None:
            messages.error(request, "Choose the school.")
        else:
            on = request.POST.get("action") == "switch_on"
            setting, _ = PrintSchoolSetting.objects.get_or_create(school=school)
            setting.enabled, setting.changed_by, setting.changed_at = on, request.user, timezone.now()
            setting.save(update_fields=["enabled", "changed_by", "changed_at"])
            messages.success(request, f"SkulGen Print orders are {'on' if on else 'off'} for {school.name}.")
        return redirect(reverse("console:print_board"))

    wanted = request.GET.get("state", "")
    orders = PrintOrder.objects.select_related("school", "product").exclude(
        state__in=(State.DRAFT, State.AWAITING_APPROVAL))
    if wanted in State.values:
        orders = orders.filter(state=wanted)
    elif wanted != "all":
        orders = orders.exclude(state__in=(State.CLOSED, State.CANCELLED))
    rows = [_row(order) for order in orders.order_by("-updated_at")[:200]]
    counts = dict(PrintOrder.objects.values_list("state").annotate(n=Count("id")))
    return render(request, "console/print_board.html", {
        "rows": rows,
        "attention": [row for row in rows if row["flags"]],
        "columns": [{"state": s, "label": State(s).label, "count": counts.get(s, 0)} for s in _BOARD],
        "drafts": counts.get(State.DRAFT, 0) + counts.get(State.AWAITING_APPROVAL, 0),
        "wanted": wanted,
        "transfers": PrintPayment.objects.filter(status=PaymentStatus.AWAITING_CHECK).count(),
        "enabled": PrintSchoolSetting.objects.filter(enabled=True).select_related("school").order_by("school__name"),
        "schools": School.objects.filter(is_active=True).order_by("name"),
        "timing": timing.setting(),
    })


def _save_timing(request) -> None:
    """The order deadline (days before a school's term ends) and the days on the road, for every school."""
    try:
        deadline, road = int(request.POST.get("deadline_days", "")), int(request.POST.get("delivery_days", ""))
    except ValueError:
        deadline = road = -1
    if not (0 <= deadline <= 120 and 0 <= road <= 60):
        messages.error(request, "Give the deadline as 0 to 120 days and delivery as 0 to 60 days.")
        return
    found = timing.setting()
    found.deadline_days, found.delivery_days = deadline, road
    found.changed_by, found.changed_at = request.user, timezone.now()
    found.save()
    messages.success(request, f"Orders are due {deadline} days before a school's term ends; delivery takes about "
                              f"{road} days.")


def _is_uuid(value) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _order_or_404(order_id) -> PrintOrder:
    order = PrintOrder.objects.select_related("school", "product", "created_by__user", "approved_by__user").filter(
        id=order_id).first()
    if order is None:
        raise Http404("There is no such order.")
    return order


def _due(value: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        raise Rejected("Choose the day it must go out by.")


def _act(request, order: PrintOrder) -> str:
    """Do the one thing the form asked for; return what to tell the operator."""
    post, user = request.POST, request.user
    action = post.get("action", "")
    if action == "assign":
        job = production.assign(user, order.id, post.get("partner_id") or None, _due(post.get("due_on")),
                                post.get("packing_note", ""))
        return f"Given to {job.partner.name}, to go out by {job.due_on:%d %b %Y}. They have been emailed."
    if action == "withdraw":
        production.withdraw(user, post.get("job_id"), post.get("reason", ""))
        return "Taken back from the printer. Give it to another."
    if action == "on_behalf":
        job_id, step = post.get("job_id"), post.get("step")
        if step == "accept":
            production.accept(user, job_id, staff=True)
        elif step == "decline":
            production.decline(user, job_id, post.get("reason", ""), staff=True)
        elif step == "start":
            production.start(user, job_id, staff=True)
        elif step == "checked":
            production.quality_checked(user, job_id, photo=None, note=post.get("note", ""), staff=True)
        elif step == "dispatched":
            production.dispatched(user, job_id, carrier=post.get("carrier", ""), tracking=post.get("tracking", ""),
                                  note=post.get("note", ""), staff=True)
        else:
            raise Rejected("Choose a step.")
        return "Done for the printer, recorded as SkulGen's."
    if action == "accept_transfer":
        payment = payments.confirm_transfer(user, post.get("reference", ""), post.get("note", ""))
        return f"Transfer {payment.reference} accepted. It counts towards the order."
    if action == "refuse_transfer":
        payments.reject_transfer(user, post.get("reference", ""), post.get("reason", ""))
        return "Transfer refused. The school sees why."
    if action == "waive":
        payments.waive(user, order.id, post.get("which", ""), post.get("reason", ""))
        return f"The {post.get('which')} was let go."
    if action == "hold":
        delivery.hold(user, order.id, post.get("reason", ""))
        return "On hold. The printer cannot move it on, and its files are closed."
    if action == "release":
        delivery.release(user, order.id)
        return "Released."
    if action == "cancel":
        cancelled = delivery.staff_cancel(user, order.id, post.get("reason", ""))
        return "Cancelled." + (" Money was paid on it: return it to the school." if cancelled.paid_minor else "")
    if action == "mark_delivered":
        delivery.mark_delivered(user, order.id, post.get("note", ""))
        return "Marked delivered."
    if action == "close":
        delivery.close(user, order.id)
        return "Closed."
    if action == "resolve":
        delivery.resolve_problem(user, order.id, post.get("outcome", ""), post.get("resolution", ""))
        return "Answered. The school sees what SkulGen did, and the order is closed."
    raise Rejected("Unknown action.")


def _message(error) -> str:
    if isinstance(error, Rejected):
        return error.message
    detail = getattr(error, "detail", None)
    return str(detail) if detail else "That could not be done."


@staff_member_required
def print_order(request, order_id):
    order = _order_or_404(order_id)
    if request.method == "POST" and request.POST.get("action") == "reprint":
        try:
            made = reprints.staff_reprint(request.user, order.id, {
                "requestId": request.POST.get("request_id", ""), "reason": request.POST.get("reason", ""),
                "studentIds": request.POST.getlist("student_ids"), "quantity": request.POST.get("quantity", ""),
                "note": request.POST.get("note", "")})
        except (Rejected, APIException) as error:
            messages.error(request, _message(error))
            return redirect(reverse("console:print_order", args=[order.id]))
        free = "free to the school" if reprints.is_free(made) else "at the normal price"
        messages.success(request, f"Reprint {made.reference} made, {free}. The school checks and approves it in the "
                                  "app; tell them in your answer to the problem.")
        return redirect(reverse("console:print_order", args=[made.id]))
    if request.method == "POST":
        try:
            messages.success(request, _act(request, order))
        except (Rejected, APIException) as error:
            messages.error(request, _message(error))
        return redirect(reverse("console:print_order", args=[order.id]))

    order.refresh_from_db()
    job = production.open_job(order)
    jobs = list(order.printer_jobs.select_related("partner", "assigned_by").order_by("-assigned_at"))
    margin = (order.total_minor - order.cost_minor) if order.total_minor is not None and order.cost_minor is not None \
        else None
    printers = [{"partner": p, "in_hand": production.work_in_hand(p)} for p in PrintPartner.objects.filter(is_active=True)]
    for row in printers:
        cap = row["partner"].daily_capacity
        row["days"] = round(row["in_hand"] / cap, 1) if cap else None
    return render(request, "console/print_order.html", {
        "order": order, "tone": _TONE.get(order.state, "tone-muted"), "label": State(order.state).label,
        # What was charged: the rest was covered by the school's package (print.md 6, step 11).
        "charged": 0 if reprints.is_free(order) else order.quantity - order.included_quantity,
        # An exam sheet order's job sheet: what the printer is told (print.md 5).
        "job_lines": sheet_orders.job_lines(order, sheet_orders.pages_each(order)) if order.sheet_kind else [],
        "flags": _flags(order, production.current_job(order)),
        "margin": margin,
        "payments": list(order.payments.select_related("initiated_by__user", "checked_by").order_by("-created_at")),
        "deposit_due": payments.deposit_due(order), "balance_due": payments.balance_due(order),
        "job": job, "jobs": jobs, "printers": printers,
        "files": production.job_files(job) if job else list(order.files.filter(round=order.files_round)),
        "downloads": list(PrintFileDownload.objects.filter(file__order=order)
                          .select_related("user", "file", "job__partner")[:50]),
        "disputes": list(order.disputes.select_related("raised_by__user", "resolved_by")),
        "open_problem": delivery.open_problem(order),
        "outcomes": DisputeOutcome.choices,
        "events": [{"event": e, "label": _ACTIONS.get(e.action, e.action.replace("_", " ").capitalize())}
                   for e in order.events.select_related("actor__user", "staff_user", "printer_user")],
        "may": {
            "assign": order.state == State.CONFIRMED and job is None,
            "withdraw": job is not None and order.state == State.ASSIGNED and job.status in (
                PrinterJobStatus.OFFERED, PrinterJobStatus.ACCEPTED),
            "hold": states.may_move(order, State.ON_HOLD, states.STAFF),
            "release": order.state == State.ON_HOLD,
            "cancel": states.may_move(order, State.CANCELLED, states.STAFF),
            "waive_deposit": order.state == State.AWAITING_PAYMENT and order.approved_at is not None
            and not order.prices_placeholder,
            "waive_balance": order.state not in states.FINAL and order.approved_at is not None
            and not order.prices_placeholder and not states.balance_settled(order),
            "mark_delivered": order.state == State.DISPATCHED,
            "close": order.state == State.DELIVERED,
        },
        "today": timezone.localdate().isoformat(),
        "reprint": _reprint_form(order),
    })


def _reprint_form(order) -> dict | None:
    """What the console's reprint form offers: the pupils the order printed, or a number of sheets."""
    if not reprints.may_reprint(order):
        return None
    import uuid

    by_number = bool(order.sheet_kind) and order.sheet_kind != SHEET_NAMED
    return {
        "request_id": uuid.uuid4().hex, "reasons": ReprintReason.choices, "by_number": by_number,
        "pupils": [] if by_number else list(checks.printed(order).order_by("position")),
        "made": list(order.reprints.order_by("created_at")),
    }


def _stream(data: bytes, mime_type: str, name: str) -> HttpResponse:
    response = HttpResponse(data, content_type=mime_type)
    response["Content-Disposition"] = f'inline; filename="{name}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@staff_member_required
def print_proof(request, payment_id):
    payment = PrintPayment.objects.select_related("proof").filter(id=payment_id).first()
    if payment is None or payment.proof is None:
        raise Http404("There is no such proof.")
    try:
        data = get_storage().read_bytes(payment.proof.storage_key, max_bytes=PROOF_MAX_BYTES)
    except MediaStorageError:
        return HttpResponse("The proof could not be read just now. Try again shortly.", status=503)
    extension = {"application/pdf": "pdf", "image/png": "png"}.get(payment.proof.mime_type, "jpg")
    return _stream(data, payment.proof.mime_type, f"{payment.reference}.{extension}")


@staff_member_required
def print_photo(request, job_id):
    job = PrintJob.objects.select_related("quality_photo").filter(id=job_id).first()
    if job is None or job.quality_photo is None:
        raise Http404("There is no such photo.")
    try:
        data = get_storage().read_bytes(job.quality_photo.storage_key, max_bytes=PHOTO_MAX_BYTES)
    except MediaStorageError:
        return HttpResponse("The photo could not be read just now. Try again shortly.", status=503)
    return _stream(data, job.quality_photo.mime_type, "quality-check")


@staff_member_required
def print_problem_photo(request, dispute_id):
    dispute = PrintDispute.objects.select_related("photo").filter(id=dispute_id).first()
    if dispute is None or dispute.photo is None:
        raise Http404("There is no such photo.")
    try:
        data = get_storage().read_bytes(dispute.photo.storage_key, max_bytes=PHOTO_MAX_BYTES)
    except MediaStorageError:
        return HttpResponse("The photo could not be read just now. Try again shortly.", status=503)
    return _stream(data, dispute.photo.mime_type, "problem")


@staff_member_required
def print_file(request, file_id):
    try:
        file, data = production.staff_open_file(request.user, file_id, ip=request.META.get("REMOTE_ADDR"))
    except APIException:
        raise Http404("There is no such file.")
    except MediaStorageError:
        return HttpResponse("The file could not be read just now. Try again shortly.", status=503)
    return _stream(data, "application/pdf", f"{production.file_name(file.order, file)}.pdf")


@staff_member_required
def printers(request):
    if request.method == "POST":
        post, action = request.POST, request.POST.get("action")
        try:
            if action == "create":
                partner = partners.create_partner(request.user, post)
                messages.success(request, f"{partner.name} added. Give them a login next.")
            elif action == "update":
                partner = partners.update_partner(request.user, post.get("partner_id"), post)
                messages.success(request, f"Saved {partner.name}.")
            elif action == "add_user":
                link, password = partners.add_user(request.user, post.get("partner_id"), email=post.get("email", ""),
                                                   full_name=post.get("full_name", ""))
                if password:
                    messages.warning(request, f"{link.user.email} can now sign in for {link.partner.name}. "
                                              f"Temporary password (shown only once): {password}")
                else:
                    messages.success(request, f"{link.user.email} can now sign in for {link.partner.name}, with "
                                              "the password they already have.")
            elif action == "remove_user":
                link = partners.remove_user(request.user, post.get("partner_id"), post.get("link_id"))
                messages.success(request, f"{link.user.email} can no longer sign in for {link.partner.name}.")
            else:
                raise Rejected("Unknown action.")
        except (Rejected, APIException) as error:
            messages.error(request, _message(error))
        return redirect(reverse("console:printers"))

    rows = []
    for partner in PrintPartner.objects.prefetch_related("users__user"):
        rows.append({"partner": partner, "in_hand": production.work_in_hand(partner),
                     "users": [link for link in partner.users.all() if link.is_active],
                     "jobs": partner.jobs.filter(status__in=OPEN_JOB_STATUSES).count()})
    return render(request, "console/printers.html", {"rows": rows, "portal_url": settings.PRINTER_PORTAL_URL})
