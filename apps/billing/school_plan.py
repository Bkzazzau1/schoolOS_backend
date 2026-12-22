"""What a school pays for SkulGen, chosen by the school itself.

Prices were approved by the owner of SkulGen on 2026-12-22 and are set on the server with the
set_plan_prices command: a fixed price per school per term, by number of students, with no
fingerprint terminal included (terminals are ordered and paid for separately). A year is three
terms with 10% off. A school with no students yet pays the smallest price; above the largest
step SkulGen quotes instead (an EnterpriseAgreement).

Every new school starts with 30 days free, with everything open, and may pay at any time. Once
the free start is over and nothing is paid, the features in premium_access.PREMIUM_CODES lock
(only while SkulGen has the locks switched on); everything else stays open.

A term here is four months and a year twelve, counted from the day the school pays - or from
the end of the time it has already paid for - never from a school calendar the school may not
have set up yet.
"""

import calendar
import math
import uuid
from dataclasses import replace
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import (
    BillingInvoice,
    BillingInvoiceLine,
    InvoiceStatus,
    PaymentAttempt,
    PaymentAttemptStatus,
    PricingBracket,
    SchoolFreeStart,
    SubscriptionEvent,
    UsageSnapshot,
)
from .pricing import (
    ANNUAL_DISCOUNT_DENOMINATOR,
    ANNUAL_DISCOUNT_NUMERATOR,
    FeeResult,
    PricingPolicyUndefined,
    _discount_reduction,
    _time_window_q,
    active_school_discount_for,
    fixed_fee_for_school,
)

FREE_START_DAYS = 30
TERM_MONTHS = 4
YEAR_TERMS = 3
CADENCES = {"term": ("Per term", TERM_MONTHS), "year": ("Per year", TERM_MONTHS * YEAR_TERMS)}
#: A free start that ends after this year is not a free start but a school SkulGen never charges.
COMPLIMENTARY_FROM_YEAR = 2090
#: Bills made here carry this in their metadata, so they are told apart from any other bill.
SOURCE = "plan"


class PlanProblem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# -- free start ------------------------------------------------------------------------------------


def give_free_start(school, *, days: int = FREE_START_DAYS, ends_at=None, note: str = "") -> SchoolFreeStart:
    """A new school's free start. Never shortened or lengthened if it already has one."""
    free_start, _ = SchoolFreeStart.objects.get_or_create(
        school=school,
        defaults={"ends_at": ends_at or timezone.now() + timedelta(days=days), "note": note},
    )
    return free_start


def _free_start(school, now) -> dict | None:
    record = SchoolFreeStart.objects.filter(school=school).first()
    if record is None:
        return None
    left = (record.ends_at - now).total_seconds() / 86400
    return {
        "endsAt": record.ends_at.isoformat(),
        "active": record.ends_at > now,
        "daysLeft": max(0, math.ceil(left)),
        "complimentary": record.ends_at.year >= COMPLIMENTARY_FROM_YEAR,
        "note": record.note,
    }


# -- prices ----------------------------------------------------------------------------------------


def payments_available() -> bool:
    """Whether SkulGen can take payment online right now (its own Paystack account, not a school's)."""
    return bool(settings.PAYSTACK_SECRET_KEY.strip())


def student_count(school) -> int:
    from apps.students.services import billable_student_count

    return billable_student_count(school)


def fee_for(school, cadence: str, *, students: int, as_of=None) -> FeeResult:
    """What this school would pay for one term or one year with this many students, before any
    free months or discounts from codes and invites. Raises PricingPolicyUndefined above every step."""
    as_of = as_of or timezone.now()
    base = fixed_fee_for_school(school, billable_student_count=max(students, 1), as_of=as_of)
    fee = base
    if cadence == "year":
        gross = base.fixed_fee_minor * YEAR_TERMS
        net = gross * ANNUAL_DISCOUNT_NUMERATOR // ANNUAL_DISCOUNT_DENOMINATOR
        fee = replace(base, fixed_fee_minor=net, gross_fee_minor=gross, discount_minor=gross - net, term_count=YEAR_TERMS)
    discount = active_school_discount_for(school, as_of=as_of)
    if discount is not None:
        cut = _discount_reduction(discount, fee.fixed_fee_minor)
        fee = replace(fee, fixed_fee_minor=fee.fixed_fee_minor - cut, discount_minor=fee.discount_minor + cut)
    return fee


def price_table(as_of=None) -> list[dict]:
    """Every price step in effect, for the school to see where it sits."""
    as_of = as_of or timezone.now()
    brackets = PricingBracket.objects.filter(
        _time_window_q(as_of, from_field="effective_from", until_field="effective_until")
    ).order_by("min_students")
    rows = []
    for b in brackets:
        year_gross = b.fixed_fee_minor * YEAR_TERMS
        rows.append({
            "minStudents": b.min_students,
            "maxStudents": b.max_students,
            "termMinor": b.fixed_fee_minor,
            "yearMinor": year_gross * ANNUAL_DISCOUNT_NUMERATOR // ANNUAL_DISCOUNT_DENOMINATOR,
        })
    return rows


def _add_months(value, months: int):
    index = value.month - 1 + months
    year, month = value.year + index // 12, index % 12 + 1
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


def paid_until(school, now=None):
    """The end of the time this school has paid for, if any of it is still to come."""
    now = now or timezone.now()
    latest = (
        BillingInvoice.objects.filter(school=school, status=InvoiceStatus.PAID, period_end__gt=now)
        .order_by("-period_end")
        .values_list("period_end", flat=True)
        .first()
    )
    return latest


def next_period(school, cadence: str, now=None):
    """The time a payment made now would cover: from now, or from the end of what is already paid."""
    now = now or timezone.now()
    start = max(now, paid_until(school, now) or now)
    return start, _add_months(start, CADENCES[cadence][1])


def options(school, *, students: int, now=None) -> list[dict]:
    from apps.promotions.rewards import preview

    now = now or timezone.now()
    result = []
    for cadence, (label, months) in CADENCES.items():
        fee = fee_for(school, cadence, students=students, as_of=now)
        start, end = next_period(school, cadence, now)
        rewards = preview(school.id, amount_minor=fee.fixed_fee_minor, period_start=start, period_end=end)
        result.append({
            "cadence": cadence,
            "label": label,
            "months": months,
            "fullMinor": fee.gross_fee_minor,
            "savedMinor": fee.discount_minor,
            "priceMinor": fee.fixed_fee_minor,
            "rewardsMinor": rewards,
            "dueMinor": fee.fixed_fee_minor - rewards,
            "coversFrom": start.isoformat(),
            "coversUntil": end.isoformat(),
        })
    return result


# -- paying ----------------------------------------------------------------------------------------


def _open_plan_bills(school):
    return BillingInvoice.objects.select_for_update().filter(
        school=school, status=InvoiceStatus.OPEN, metadata__source=SOURCE
    )


def _recent_attempt(invoice, now):
    window = timedelta(minutes=settings.PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES)
    return (
        PaymentAttempt.objects.filter(
            invoice=invoice,
            status__in=(PaymentAttemptStatus.INITIALIZED, PaymentAttemptStatus.PENDING),
            created_at__gt=now - window,
        )
        .order_by("-created_at")
        .first()
    )


def _cancel_bill(invoice, now) -> None:
    """An unpaid plan bill the owner has moved on from: cancelled, its free months given back."""
    from apps.promotions.rewards import give_back

    give_back(invoice)
    PaymentAttempt.objects.filter(
        invoice=invoice, status__in=(PaymentAttemptStatus.INITIALIZED, PaymentAttemptStatus.PENDING)
    ).update(status=PaymentAttemptStatus.CANCELLED, failure_message="Cancelled: a new payment was started.", updated_at=now)
    invoice.status = InvoiceStatus.VOID
    invoice.metadata = {**invoice.metadata, "cancelledAt": now.isoformat(), "cancelledBecause": "a new payment was started"}
    invoice.save(update_fields=["status", "metadata"])


def make_bill(school, cadence: str, *, actor) -> BillingInvoice:
    """The bill for paying now: one term or one year, at this school's price, less any free months
    or discounts it has earned. A bill nothing is left to pay on is paid at once. An unpaid bill
    from an earlier try is cancelled first, unless a checkout on it was started only minutes ago
    (then that same bill is used again, so tapping twice never charges twice)."""
    from apps.promotions.rewards import record_uses, take_rewards

    from .services import ensure_organization_subscription

    if cadence not in CADENCES:
        raise PlanProblem("Choose per term or per year.")
    if school.organization_id is None:
        raise PlanProblem("This school is not on a SkulGen account yet.")
    now = timezone.now()
    students = student_count(school)
    with transaction.atomic():
        for open_bill in _open_plan_bills(school):
            if _recent_attempt(open_bill, now) is not None:
                if open_bill.metadata.get("cadence") == cadence:
                    return open_bill
                raise PlanProblem(
                    "A payment was started a few minutes ago. Finish it, or try again in "
                    f"{settings.PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES} minutes."
                )
            _cancel_bill(open_bill, now)

        try:
            fee = fee_for(school, cadence, students=students, as_of=now)
        except PricingPolicyUndefined as problem:
            raise PlanProblem(
                "Your school is larger than our standard prices cover. SkulGen will send you a quote: "
                "write to hello@skulgen.com."
            ) from problem
        start, end = next_period(school, cadence, now)
        subscription = ensure_organization_subscription(school.organization)
        snapshot = UsageSnapshot.objects.create(
            organization_id=school.organization_id, subscription=subscription,
            period_start=start, period_end=end, active_school_count=1,
            billable_student_count=students, source="plan_choice",
            metadata={"schoolId": str(school.id), "cadence": cadence},
        )
        fee, rewards_taken = take_rewards(school.id, fee, period_start=start, period_end=end)
        due = fee.fixed_fee_minor
        invoice = BillingInvoice.objects.create(
            organization_id=school.organization_id,
            subscription=subscription,
            school=school,
            usage_snapshot=snapshot,
            number=f"SOS-{now:%Y%m%d}-{uuid.uuid4().hex[:10].upper()}",
            currency=fee.currency,
            base_amount_minor=due,
            billable_student_count=students,
            amount_due_minor=due,
            amount_paid_minor=0,
            status=InvoiceStatus.OPEN if due else InvoiceStatus.PAID,
            period_start=start,
            period_end=end,
            due_at=now + timedelta(days=7),
            paid_at=None if due else now,
            metadata={
                "source": SOURCE,
                "cadence": cadence,
                "planCode": subscription.plan.code if subscription.plan else "",
                "pricingMode": "fixed_bracket",
                "chosenBy": str(actor.id) if actor else "",
            },
        )
        BillingInvoiceLine.objects.create(
            invoice=invoice, school=school, billable_student_count=students, currency=fee.currency,
            fixed_fee_minor=fee.fixed_fee_minor, pricing_source=fee.source,
            bracket_min_students=fee.min_students, bracket_max_students=fee.max_students,
            pricing_bracket_id=fee.bracket_id, enterprise_agreement_id=fee.enterprise_agreement_id,
            gross_fee_minor=fee.gross_fee_minor, discount_minor=fee.discount_minor, term_count=fee.term_count,
            period_start=start, period_end=end,
        )
        if rewards_taken:
            invoice.metadata["rewards"] = record_uses(invoice, rewards_taken)
            invoice.save(update_fields=["metadata"])
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event="plan_bill_made",
            from_status=subscription.status,
            to_status=subscription.status,
            detail={"invoiceId": str(invoice.id), "schoolId": str(school.id), "cadence": cadence,
                    "amountMinor": due, "students": students},
        )
    return invoice


def start_payment(school, cadence: str, *, actor) -> dict:
    """Makes the bill and, unless nothing is left to pay, opens a Paystack checkout for it."""
    from .payments import get_or_initialize_invoice_payment
    from .services import serialize_payment_attempt

    if not payments_available():
        raise PlanProblem("Paying online is not switched on yet. SkulGen will tell you as soon as it is.")
    invoice = make_bill(school, cadence, actor=actor)
    if invoice.status == InvoiceStatus.PAID:
        return {"paid": True, "invoice": bill_row(invoice), "payment": None}
    attempt = get_or_initialize_invoice_payment(invoice, actor=actor, email=actor.email, provider_code="paystack")
    return {"paid": False, "invoice": bill_row(invoice), "payment": serialize_payment_attempt(attempt)}


def check_payment(school, reference: str) -> dict:
    """After the owner comes back from Paystack: asks Paystack whether it was paid."""
    from .payments import verify_payment_attempt
    from .services import serialize_payment_attempt

    attempt = PaymentAttempt.objects.select_related("invoice").filter(reference=reference, invoice__school=school).first()
    if attempt is None:
        raise PlanProblem("That payment was not found for this school.")
    attempt = verify_payment_attempt(attempt)
    invoice = BillingInvoice.objects.get(pk=attempt.invoice_id)
    return {"paid": invoice.status == InvoiceStatus.PAID, "invoice": bill_row(invoice), "payment": serialize_payment_attempt(attempt)}


# -- what the school sees --------------------------------------------------------------------------


def bill_row(invoice: BillingInvoice) -> dict:
    return {
        "id": str(invoice.id),
        "number": invoice.number,
        "status": invoice.status,
        "cadence": (invoice.metadata or {}).get("cadence", ""),
        "amountMinor": invoice.amount_due_minor,
        "currency": invoice.currency,
        "periodStart": invoice.period_start.isoformat() if invoice.period_start else None,
        "periodEnd": invoice.period_end.isoformat() if invoice.period_end else None,
        "issuedAt": invoice.issued_at.isoformat(),
        "paidAt": invoice.paid_at.isoformat() if invoice.paid_at else None,
        "rewards": (invoice.metadata or {}).get("rewards", []),
    }


def _pending(school, now) -> dict | None:
    bill = (
        BillingInvoice.objects.filter(school=school, status=InvoiceStatus.OPEN, metadata__source=SOURCE)
        .order_by("-issued_at")
        .first()
    )
    if bill is None:
        return None
    attempt = _recent_attempt(bill, now)
    return {
        "invoice": bill_row(bill),
        "reference": attempt.reference if attempt else None,
        "checkoutUrl": (attempt.checkout_url or None) if attempt else None,
    }


def summary(school, *, can_pay: bool) -> dict:
    """Everything the Subscription page shows: the school's price for its number of students, the
    free start, what is paid, what locks, and its bills."""
    from .premium_access import NEVER_LOCKED, resolve_school_entitlements, school_premium_access

    now = timezone.now()
    on_account = school.organization_id is not None
    students = student_count(school)
    free_start = _free_start(school, now)
    paid = school_premium_access(school, as_of=now)
    until = paid_until(school, now)

    quote = False
    price_options, bracket = [], None
    try:
        price_options = options(school, students=students, now=now)
        base = fixed_fee_for_school(school, billable_student_count=max(students, 1), as_of=now)
        bracket = {"minStudents": base.min_students, "maxStudents": base.max_students}
    except PricingPolicyUndefined:
        quote = True

    if not on_account:
        state = "not_on_account"
    elif free_start and free_start["complimentary"]:
        state = "complimentary"
    elif paid:
        state = "paid"
    elif free_start and free_start["active"]:
        state = "free_start"
    else:
        state = "unpaid"

    entitlements = resolve_school_entitlements(school)
    # Locked only while SkulGen has the locks switched on; otherwise everything is open whatever is paid.
    features = [
        {"code": code, "label": entry["label"], "locked": settings.PREMIUM_ENFORCEMENT_ENABLED and not entry["available"]}
        for code, entry in entitlements.items()
    ]
    bills = BillingInvoice.objects.filter(school=school).exclude(status=InvoiceStatus.VOID).order_by("-issued_at")[:12]
    return {
        "schoolId": str(school.id),
        "schoolName": school.name,
        "state": state,
        "onAccount": on_account,
        "canPay": can_pay,
        "students": students,
        "bracket": bracket,
        "quote": quote,
        "options": price_options,
        "freeStart": free_start,
        "paidUntil": until.isoformat() if until else None,
        "locksOn": settings.PREMIUM_ENFORCEMENT_ENABLED,
        "features": features,
        "alwaysIncluded": list(NEVER_LOCKED),
        "paymentsAvailable": payments_available(),
        "pending": _pending(school, now) if can_pay else None,
        "bills": [bill_row(b) for b in bills] if can_pay else [],
        "prices": price_table(now),
        "terminalNote": "Fingerprint gate terminals are not included: they are ordered and paid for separately.",
    }
