"""What a school pays for SkulGen, chosen by the school itself.

Since 2027-01-02 a school picks a package (apps.billing.packages): a set of features with a price per student per
term, charged for at least the package's minimum number of students (50). No fingerprint terminal is included
(terminals are ordered and paid for separately). A year is three terms with 10% off. A school with an
EnterpriseAgreement pays that instead, for everything. Moving up to a bigger package while paid time is left starts
at once, for the difference over the time left; any other choice starts when the paid time ends.

Every new school starts with 30 days free, with everything open, and may pay at any time. Once the free start is
over, it has its paid package's features, or only the features every school has when nothing is paid (only while
SkulGen has the locks switched on; until then everything stays open).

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

from . import packages
from .models import (
    BillingInvoice,
    BillingInvoiceLine,
    InvoiceStatus,
    PaymentAttempt,
    PaymentAttemptStatus,
    SchoolFreeStart,
    SubscriptionEvent,
    UsageSnapshot,
)
from .package_models import FeaturePackage
from .pricing import (
    ANNUAL_DISCOUNT_NUMERATOR,
    ANNUAL_DISCOUNT_DENOMINATOR,
    FeeResult,
    PricingPolicyUndefined,
    _discount_reduction,
    active_enterprise_agreement_for,
    active_school_discount_for,
)

FREE_START_DAYS = 30
TERM_MONTHS = 4
YEAR_TERMS = 3
CADENCES = {"term": ("Per term", TERM_MONTHS), "year": ("Per year", TERM_MONTHS * YEAR_TERMS)}
#: Moving up to a bigger package now, paying the difference for the paid time left.
UPGRADE = "upgrade"
#: How long one term of paid time is, for working out what the rest of it is worth.
TERM_DAYS = 365.25 / YEAR_TERMS
NOT_FINAL = "These prices are not final yet, so paying is not open. SkulGen will tell you as soon as it is."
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


def _discounted(school, fee: FeeResult, as_of) -> FeeResult:
    discount = active_school_discount_for(school, as_of=as_of)
    if discount is None:
        return fee
    cut = _discount_reduction(discount, fee.fixed_fee_minor)
    return replace(fee, fixed_fee_minor=fee.fixed_fee_minor - cut, discount_minor=fee.discount_minor + cut)


def fee_for(school, cadence: str, *, students: int, package: FeaturePackage, as_of=None) -> FeeResult:
    """What this school would pay for one term or one year of this package with this many students, before any
    free months or rewards from codes and invites. Raises PricingPolicyUndefined when the package has no price."""
    as_of = as_of or timezone.now()
    base = packages.term_fee(school, package, students=students, as_of=as_of)
    return _discounted(school, packages.for_cadence(base.fee, cadence), as_of)


def upgrade_difference(school, package: FeaturePackage, *, students: int, as_of=None) -> dict | None:
    """Moving up to a bigger package while paid time is left: it starts now, and the school pays only the difference
    for the paid time still to come. None when that does not apply (nothing paid for a package, the same or a
    smaller package, an enterprise agreement)."""
    as_of = as_of or timezone.now()
    current = packages.in_force(school, as_of=as_of)
    if current.mode != "package" or current.package is None:
        return None
    if current.package.pk == package.pk or package.position <= current.package.position:
        return None
    until = paid_until(school, as_of)
    if until is None or until <= as_of or active_enterprise_agreement_for(school, as_of=as_of) is not None:
        return None
    per_term = max(0, fee_for(school, "term", students=students, package=package, as_of=as_of).fixed_fee_minor
                   - fee_for(school, "term", students=students, package=current.package, as_of=as_of).fixed_fee_minor)
    if (current.invoice.metadata or {}).get("cadence") == "year":
        per_term = per_term * ANNUAL_DISCOUNT_NUMERATOR // ANNUAL_DISCOUNT_DENOMINATOR
    days_left = (until - as_of) / timedelta(days=1)
    # Never more than the whole difference for the terms left: a calendar term can be a day or two longer than
    # the average one the price per day is worked out from.
    whole_terms = max(1, round(days_left / TERM_DAYS))
    amount = min(math.ceil(per_term * days_left / TERM_DAYS), per_term * whole_terms)
    return {"from": current.package, "until": until, "amountMinor": amount}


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


def options(school, *, students: int, package: FeaturePackage, now=None) -> list[dict]:
    """The ways to pay for this package now: moving up at once (when it is bigger than the paid one), a term, a year."""
    from apps.promotions.rewards import preview

    now = now or timezone.now()
    result = []
    up = upgrade_difference(school, package, students=students, as_of=now)
    if up is not None:
        result.append({
            "cadence": UPGRADE, "label": f"Move up from {up['from'].name} now", "months": 0,
            "fullMinor": up["amountMinor"], "savedMinor": 0, "priceMinor": up["amountMinor"], "rewardsMinor": 0,
            "dueMinor": up["amountMinor"], "coversFrom": now.isoformat(), "coversUntil": up["until"].isoformat(),
        })
    for cadence, (label, months) in CADENCES.items():
        fee = fee_for(school, cadence, students=students, package=package, as_of=now)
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


def choose_package(code) -> FeaturePackage:
    package = FeaturePackage.objects.filter(code=str(code or "").strip(), is_active=True).first()
    if package is None:
        raise PlanProblem("Choose one of the packages.")
    return package


def make_bill(school, cadence: str, *, actor, package: FeaturePackage) -> BillingInvoice:
    """The bill for paying now: one term or one year of this package at this school's price, less any free months
    or discounts it has earned, or the difference for moving up to it at once. A bill nothing is left to pay on is
    paid at once. An unpaid bill from an earlier try is cancelled first, unless a checkout on it was started only
    minutes ago (then that same bill is used again, so tapping twice never charges twice)."""
    from apps.promotions.rewards import record_uses, take_rewards

    from .services import ensure_organization_subscription

    if cadence not in CADENCES and cadence != UPGRADE:
        raise PlanProblem("Choose per term or per year.")
    if school.organization_id is None:
        raise PlanProblem("This school is not on a SkulGen account yet.")
    now = timezone.now()
    students = student_count(school)
    with transaction.atomic():
        for open_bill in _open_plan_bills(school):
            if _recent_attempt(open_bill, now) is not None:
                meta = open_bill.metadata or {}
                if meta.get("cadence") == cadence and meta.get("packageCode", "") in ("", package.code):
                    return open_bill
                raise PlanProblem(
                    "A payment was started a few minutes ago. Finish it, or try again in "
                    f"{settings.PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES} minutes."
                )
            _cancel_bill(open_bill, now)

        try:
            base = packages.term_fee(school, package, students=students, as_of=now)
        except PricingPolicyUndefined as problem:
            raise PlanProblem(f"{package.name} has no price yet. Choose another package.") from problem
        if base.price is not None and not base.price.approved:
            raise PlanProblem(NOT_FINAL)
        rewards_taken = []
        if cadence == UPGRADE:
            up = upgrade_difference(school, package, students=students, as_of=now)
            if up is None:
                raise PlanProblem("There is no paid time to move up for. Choose per term or per year.")
            start, end = now, up["until"]
            fee = replace(base.fee, fixed_fee_minor=up["amountMinor"], gross_fee_minor=up["amountMinor"],
                          discount_minor=0, term_count=None)
        else:
            fee = fee_for(school, cadence, students=students, package=package, as_of=now)
            start, end = next_period(school, cadence, now)
        subscription = ensure_organization_subscription(school.organization)
        snapshot = UsageSnapshot.objects.create(
            organization_id=school.organization_id, subscription=subscription,
            period_start=start, period_end=end, active_school_count=1,
            billable_student_count=students, source="plan_choice",
            metadata={"schoolId": str(school.id), "cadence": cadence, "packageCode": package.code},
        )
        if cadence != UPGRADE:
            fee, rewards_taken = take_rewards(school.id, fee, period_start=start, period_end=end)
        due = fee.fixed_fee_minor
        enterprise = base.package is None
        priced = {} if enterprise else {
            "packageCode": package.code, "packageName": package.name,
            "perStudentMinor": base.price.per_student_minor, "minStudents": base.price.min_students,
            "chargedStudents": base.charged_students, "packagePriceId": str(base.price.id),
        }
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
                "pricingMode": "enterprise" if enterprise else "per_student",
                "chosenBy": str(actor.id) if actor else "",
                **priced,
            },
        )
        BillingInvoiceLine.objects.create(
            invoice=invoice, school=school, billable_student_count=students, currency=fee.currency,
            fixed_fee_minor=fee.fixed_fee_minor, pricing_source=fee.source,
            bracket_min_students=None, bracket_max_students=None,
            pricing_bracket_id=None, enterprise_agreement_id=fee.enterprise_agreement_id,
            gross_fee_minor=fee.gross_fee_minor, discount_minor=fee.discount_minor, term_count=fee.term_count,
            period_start=start, period_end=end, metadata=priced,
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
                    "amountMinor": due, "students": students, "packageCode": "" if enterprise else package.code},
        )
    return invoice


def start_payment(school, cadence: str, *, actor, package_code: str = "") -> dict:
    """Makes the bill and, unless nothing is left to pay, opens a Paystack checkout for it. Without a package (an app
    from before packages), the package the school has now, or else the first one."""
    from .payments import get_or_initialize_invoice_payment
    from .services import serialize_payment_attempt

    if not payments_available():
        raise PlanProblem("Paying online is not switched on yet. SkulGen will tell you as soon as it is.")
    invoice = make_bill(school, cadence, actor=actor, package=_package_for(school, package_code))
    if invoice.status == InvoiceStatus.PAID:
        return {"paid": True, "invoice": bill_row(invoice), "payment": None}
    attempt = get_or_initialize_invoice_payment(invoice, actor=actor, email=actor.email, provider_code="paystack")
    return {"paid": False, "invoice": bill_row(invoice), "payment": serialize_payment_attempt(attempt)}


def _package_for(school, code: str) -> FeaturePackage:
    if code:
        return choose_package(code)
    current = packages.in_force(school).package
    if current is not None and current.is_active:
        return current
    first = packages.choosable()
    if not first:
        raise PlanProblem("No package can be chosen yet. SkulGen will tell you as soon as one can.")
    return first[0][0]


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
        "packageCode": (invoice.metadata or {}).get("packageCode", ""),
        "packageName": (invoice.metadata or {}).get("packageName", ""),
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


def _package_rows(school, students: int, current, now) -> list[dict]:
    rows = []
    for package, price in packages.choosable(now):
        row = packages.describe_package(package, price)
        row["chargedStudents"] = max(students, price.min_students)
        row["current"] = current is not None and current.pk == package.pk
        try:
            row["options"] = options(school, students=students, package=package, now=now)
        except PricingPolicyUndefined:
            row["options"] = []
        rows.append(row)
    return rows


def summary(school, *, can_pay: bool) -> dict:
    """Everything the Subscription page shows: the packages and what each costs this school for its number of
    students, every SkulGen feature with the ones it has ticked, the free start, what is paid, and its bills."""
    from .premium_access import NEVER_LOCKED, resolve_school_entitlements, school_premium_access

    now = timezone.now()
    on_account = school.organization_id is not None
    students = student_count(school)
    free_start = _free_start(school, now)
    paid = school_premium_access(school, as_of=now)
    until = paid_until(school, now)
    force = packages.in_force(school, as_of=now)
    package_rows = _package_rows(school, students, force.package, now)
    enterprise = active_enterprise_agreement_for(school, as_of=now) is not None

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

    usable = force.features
    catalog = [{**row, "included": usable is None or row["code"] in usable} for row in packages.catalog_rows()]
    entitlements = resolve_school_entitlements(school)
    # Locked only while SkulGen has the locks switched on; otherwise everything is open whatever is paid.
    features = [
        {"code": code, "label": entry["label"], "locked": settings.PREMIUM_ENFORCEMENT_ENABLED and not entry["available"]}
        for code, entry in entitlements.items()
    ]
    # For an app from before packages: the plan it can show is the school's own package, or the first one.
    shown = next((row for row in package_rows if row["current"]), package_rows[0] if package_rows else None)
    bills = BillingInvoice.objects.filter(school=school).exclude(status=InvoiceStatus.VOID).order_by("-issued_at")[:12]
    return {
        "schoolId": str(school.id),
        "schoolName": school.name,
        "state": state,
        "onAccount": on_account,
        "canPay": can_pay,
        "students": students,
        "bracket": None,
        "quote": not package_rows,
        "options": shown["options"] if shown else [],
        "packages": package_rows,
        "enterprise": enterprise,
        "inForce": {
            "mode": force.mode,
            "reason": force.reason,
            "packageCode": force.package.code if force.package else "",
            "packageName": force.package.name if force.package else "",
        },
        "catalog": catalog,
        "freeStart": free_start,
        "paidUntil": until.isoformat() if until else None,
        "locksOn": settings.PREMIUM_ENFORCEMENT_ENABLED,
        "features": features,
        "alwaysIncluded": list(NEVER_LOCKED),
        "paymentsAvailable": payments_available(),
        "pending": _pending(school, now) if can_pay else None,
        "bills": [bill_row(b) for b in bills] if can_pay else [],
        "prices": [],
        "terminalNote": "Fingerprint gate terminals are not included: they are ordered and paid for separately.",
    }
