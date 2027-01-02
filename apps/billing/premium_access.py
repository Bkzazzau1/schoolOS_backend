"""Per-school, per-term premium-feature access - the second half of premium entitlement
resolution, alongside the organization-level commercial-plan check (whether a feature code is
enabled at all, independent of any one school's payment).

A premium feature requires BOTH: the organization's commercial plan to have that entitlement
enabled (a plan-wide, commercial on/off switch - independent of lifecycle status), AND this
specific school's own current billing period to have a paid invoice
(school_premium_access()). Deliberately does NOT also require the organization's lifecycle
access_mode to be "full": since Phase C's independent per-school billing change, each active
school gets its own invoice, paid independently of its siblings, so the organization's
overall status can be dragged toward "restricted" by one unpaid school without that school's
paid sibling ever losing its own premium access - "do not rely solely on the organization-wide
subscription status" is explicit in the brief this implements. A school whose organization
drops to "restricted"/"suspended" still loses *essential* access the ordinary way
(apps.core.permissions); premium access here is judged solely by this school's own invoices.

Nothing in this module is wired into any live feature's request path yet. These functions are
the reusable foundation the freemium policy calls for; which premium entity types or actions
actually call require_premium_entitlement(), and when that goes live, are separate, explicitly
authorized steps - see the design report for the full candidate list and why each one either
qualifies today or doesn't (performance analytics, AI tooling and "advanced financial
analytics" all turned out to have no backend implementation to gate yet, verified against the
actual repository rather than assumed from an earlier proposal).
"""

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from .academic_periods import active_session_for_school, active_term_for_school, term_bounds
from .census import current_census
from .models import BillingInvoice, InvoiceStatus, SchoolBillingMeterSnapshot, SchoolFreeStart
from .pricing import PricingPolicyUndefined, priced_fee_for_school
from .services import ensure_organization_subscription, resolved_entitlements, serialize_payment_attempt

#: Verified against real, currently-implemented code (apps/cbt/services.py's automatic scoring
#: in submit_attempt(), reached only from CbtTestHandler's "publish" action, and
#: apps/report_cards/services.py's generate_report_card()/compile_class_report_cards(), reached
#: only from ReportCardBatchHandler's "compile" action) - not carried over from any earlier,
#: unverified proposal.
CBT_EXAM_PUBLISH = "cbt_exam_publish"
REPORT_CARD_GENERATION = "report_card_generation"
#: Added when plans began (2026-12-22): the features the owner of SkulGen chose to need a paid
#: plan once a school's 30-day free start is over. Staff clocking in from their own phone
#: (apps.administration.staff_clock, checked against the school's Wi-Fi), printing student ID
#: cards (made in the app, which asks here first), and parents ordering from the school store
#: in the app (apps.schoolstore's parent shop).
STAFF_PHONE_CLOCK_IN = "staff_phone_clock_in"
STUDENT_ID_CARDS = "student_id_cards"
PARENT_STORE_ORDERING = "parent_store_ordering"
PREMIUM_CODES = (
    STAFF_PHONE_CLOCK_IN, REPORT_CARD_GENERATION, CBT_EXAM_PUBLISH, STUDENT_ID_CARDS, PARENT_STORE_ORDERING,
)
#: How each one is named to a school.
PREMIUM_LABELS = {
    STAFF_PHONE_CLOCK_IN: "Wi-Fi clock-in for staff",
    REPORT_CARD_GENERATION: "Making report cards",
    CBT_EXAM_PUBLISH: "Publishing CBT exams",
    STUDENT_ID_CARDS: "Printing ID cards",
    PARENT_STORE_ORDERING: "Parents ordering from the school store",
}
#: What a school keeps whether it has paid or not - its own records are never held back.
NEVER_LOCKED = (
    "Student and staff records",
    "Class attendance registers",
    "Entering scores",
    "Viewing and exporting all your data",
    "Parents paying school fees",
)
#: Says nothing about where to pay: the Android app may not point anyone to a way of paying
#: outside Google Play (see the app's subscription_checkout_policy.dart).
NOT_PAID_MESSAGE = "This needs a paid SkulGen plan: the school's free 30 days are over and the plan is not paid yet."


def in_free_start(school, *, as_of=None) -> bool:
    """Whether this school is still in its free start, when everything is open without paying.
    A school with no free start on record (one from before plans, or made outside sign-up) has none."""

    as_of = as_of or timezone.now()
    return SchoolFreeStart.objects.filter(school=school, ends_at__gt=as_of).exists()


def current_school_invoice(school, *, as_of=None) -> BillingInvoice | None:
    """The invoice that covers this specific school's current billing period, if any - the one
    source of truth both school_premium_access() and the school-scoped entitlement API read,
    so a display can never disagree with the actual gate.

    Prefers a per-school invoice (BillingInvoice.school, set on every invoice issued since the
    per-school independent billing change); a sibling school's different period or a different
    organization's school is never matched. Falls back to a historical, pre-Phase-C combined
    invoice (``school`` is null on those) only when no per-school invoice exists for this
    period at all, and only one that actually covers this school (one of its
    BillingInvoiceLine rows names it) - paid or not; callers that care only about payment use
    school_premium_access() instead.
    """

    as_of = as_of or timezone.now()
    invoice = (
        BillingInvoice.objects.filter(
            school=school,
            period_start__lte=as_of,
            period_end__gt=as_of,
        )
        .order_by("-issued_at", "-id")
        .first()
    )
    if invoice is not None or school.organization_id is None:
        return invoice
    return (
        BillingInvoice.objects.filter(
            school__isnull=True,
            organization_id=school.organization_id,
            period_start__lte=as_of,
            period_end__gt=as_of,
            lines__school=school,
        )
        .order_by("-issued_at", "-id")
        .first()
    )


def school_premium_access(school, *, as_of=None) -> bool:
    """Whether this specific school's current billing period has a paid invoice covering it.

    Fails closed: no invoice yet for the period covering `as_of` means premium stays locked,
    never silently unlocked just because the organization's lifecycle status looks healthy.
    A historical invoice (see current_school_invoice()) only ever unlocks access when it was
    itself PAID - one that was never paid gives no fallback access, this never unlocks a
    payment that was never confirmed, it only preserves one that genuinely already was.
    """

    invoice = current_school_invoice(school, as_of=as_of)
    return invoice is not None and invoice.status == InvoiceStatus.PAID


def require_premium_entitlement(school, *, code: str, current_value: int | None = None) -> None:
    """Raises unless both premium conditions hold for this school: its organization's
    commercial plan has `code` enabled at all (a plan-wide switch, not an access_mode check),
    and this school's own current billing period is actually paid (school_premium_access()).

    A school with no organization is outside SkulGen's SaaS billing entirely - the same,
    narrowly-scoped legacy exemption apps.core.permissions already gives it for the ordinary
    subscription gate (schools created before the SaaS account layer). Every school created
    through the normal provisioning flow (apps.organizations.services.provision_school) is
    always attached to an organization, so this exemption has no path to apply to a new
    school going forward - it is not an unintended permanent free-premium bypass, only a
    reviewed accommodation for pre-existing data.
    """

    organization = school.organization
    if organization is None:
        return
    subscription = ensure_organization_subscription(organization)
    resolved = resolved_entitlements(subscription).get(code)
    if resolved is None or not resolved["enabled"]:
        raise PermissionDenied(
            "Your current SkulGen plan does not include this feature."
        )
    if (
        current_value is not None
        and resolved["limit"] is not None
        and current_value >= resolved["limit"]
    ):
        raise PermissionDenied(
            "You have reached the limit for this feature."
        )
    # What the school may use now: everything in its free start, its paid package, or only the basics when nothing
    # is paid (apps.billing.packages).
    from . import features, packages

    force = packages.in_force(school)
    feature = features.feature_for_lock(code)
    usable = force.features
    if usable is None or feature is None or feature.code in usable:
        return
    raise PermissionDenied(NOT_PAID_MESSAGE if force.mode == "basics" else packages.not_included_message(feature))


def enforce_premium(school, *, code: str) -> None:
    """require_premium_entitlement(), but only once SkulGen has switched the locks on
    (settings.PREMIUM_ENFORCEMENT_ENABLED) - the same switch the sync gate obeys."""

    if settings.PREMIUM_ENFORCEMENT_ENABLED:
        require_premium_entitlement(school, code=code)


def resolve_school_entitlements(school) -> dict[str, dict]:
    """A read-only, non-raising view of require_premium_entitlement()'s own two real checks -
    the source of truth the school-scoped entitlement API (apps.billing.views) reads for
    display. Distinguishes the three things Phase D's brief requires kept separate, as three
    separate fields rather than one collapsed boolean:

    - ``planEnabled``: the organization's commercial plan entitlement switch
      (resolved_entitlements()) - independent of any one school's payment.
    - ``schoolPaid``: this specific school's own current-period payment
      (school_premium_access()) - independent of the plan switch and of every sibling school.
    - ``available``: what require_premium_entitlement() would actually decide today, called
      directly rather than re-derived, so this can never drift from the real gate's own
      message. (The top-level ``premiumEnforcementEnabled`` flag is the fourth, orthogonal
      dimension: whether any of this is actually enforced yet at all.)

    A school with no organization is outside SkulGen's SaaS billing entirely (the same
    legacy exemption require_premium_entitlement() itself has) - planEnabled and schoolPaid
    both read as true for it, matching available.
    """

    organization = school.organization
    resolved = resolved_entitlements(ensure_organization_subscription(organization)) if organization else {}

    result = {}
    for code in PREMIUM_CODES:
        entry = resolved.get(code)
        plan_enabled = organization is None or bool(entry and entry["enabled"])
        school_paid = organization is None or school_premium_access(school)
        try:
            require_premium_entitlement(school, code=code)
        except PermissionDenied as refused:
            result[code] = {
                "label": PREMIUM_LABELS[code],
                "planEnabled": plan_enabled,
                "schoolPaid": school_paid,
                "available": False,
                "reason": str(refused),
            }
        else:
            result[code] = {
                "label": PREMIUM_LABELS[code],
                "planEnabled": plan_enabled,
                "schoolPaid": school_paid,
                "available": True,
                "reason": "",
            }
    return result


def _serialize_term_brief(term) -> dict | None:
    if term is None:
        return None
    return {
        "id": str(term.id),
        "code": term.code,
        "name": term.name,
        "startsOn": term.starts_on.isoformat(),
        "endsOn": term.ends_on.isoformat(),
    }


def _serialize_session_brief(session) -> dict | None:
    if session is None:
        return None
    return {
        "id": str(session.id),
        "code": session.code,
        "name": session.name,
        "startsOn": session.starts_on.isoformat(),
        "endsOn": session.ends_on.isoformat(),
    }


def serialize_school_entitlement_status(school, *, viewer_role: str | None, billing_authority: bool) -> dict:
    """The full school-scoped subscription/entitlement payload - built entirely from this
    school's own state (its own academic calendar, its own census, its own invoice; never the
    organization's overall accessMode and never a sibling school's payment). Sensitive
    commercial detail (invoice id/number, due date, exact amounts) is included only when
    `billing_authority` is true - every other field here is safe for any active member of the
    school to see, including why a premium capability is currently unavailable.
    """

    now = timezone.now()
    today = timezone.localdate()
    organization = school.organization

    term = active_term_for_school(school, as_of_date=today)
    session = active_session_for_school(school, as_of_date=today)
    invoice = current_school_invoice(school, as_of=now) if organization is not None else None

    if organization is None:
        payment_status = "not_applicable"
    elif invoice is None:
        payment_status = "no_invoice_yet"
    elif invoice.status == InvoiceStatus.PAID:
        payment_status = "paid"
    else:
        payment_status = "unpaid"

    meter = (
        SchoolBillingMeterSnapshot.objects.filter(school=school, authoritative=True)
        .order_by("-measured_at", "-id")
        .first()
    )
    enrollment = None
    if meter is not None:
        enrollment = {
            "billableStudentCount": meter.billable_student_count,
            "measuredAt": meter.measured_at.isoformat(),
            "bracketMinStudents": None,
            "bracketMaxStudents": None,
            "pricingSource": None,
            "undefinedReason": None,
        }
        try:
            fee = priced_fee_for_school(
                school, billable_student_count=meter.billable_student_count, as_of=now
            )
        except PricingPolicyUndefined as problem:
            # Never invents a price: zero enrollment, or above every bracket with no
            # enterprise agreement on file, surfaces as an explicit reason, not a number.
            enrollment["undefinedReason"] = str(problem)
        else:
            enrollment["bracketMinStudents"] = fee.min_students
            enrollment["bracketMaxStudents"] = fee.max_students
            enrollment["pricingSource"] = fee.source

    # The authoritative census status for this school's current term (Phase D Stage 3, Task
    # 1 requirement 4) - never shown for MONTHLY/ANNUAL subscriptions, which have no
    # per-school period for a census to be scoped to. None here means either no active term,
    # or (today, with no census_cutoff_days approved on any real plan) that nothing about
    # this model has fired yet for this period - never an error.
    census = None
    if term is not None:
        term_start, term_end = term_bounds(term)
        census_record = current_census(school, period_start=term_start, period_end=term_end)
        if census_record is not None:
            census = {
                "status": census_record.status,
                "billableStudentCount": census_record.billable_student_count,
                "cutoffAt": census_record.cutoff_at.isoformat() if census_record.cutoff_at else None,
                "frozenAt": census_record.frozen_at.isoformat() if census_record.frozen_at else None,
                "isEarly": census_record.is_early,
                "exceptionReason": census_record.exception_reason,
            }

    billing = None
    if billing_authority and invoice is not None:
        # The invoice's own latest payment attempt (never created here - just read), so a
        # Flutter client reopening the subscription screen can recover a pending checkout
        # ("Refresh payment") from the server's own record instead of only its own in-memory
        # state, and never has a reason to start a second one just to check on the first.
        latest_attempt = invoice.payment_attempts.order_by("-created_at", "-id").first()
        billing = {
            "organizationId": str(organization.id),
            "invoiceId": str(invoice.id),
            "invoiceNumber": invoice.number,
            "status": invoice.status,
            "amountDueMinor": invoice.amount_due_minor,
            "amountPaidMinor": invoice.amount_paid_minor,
            "currency": invoice.currency,
            "dueAt": invoice.due_at.isoformat() if invoice.due_at else None,
            "issuedAt": invoice.issued_at.isoformat(),
            "payable": invoice.status == InvoiceStatus.OPEN,
            "latestPaymentAttempt": (
                serialize_payment_attempt(latest_attempt) if latest_attempt is not None else None
            ),
        }

    return {
        "schoolId": str(school.id),
        "schoolName": school.name,
        "organizationId": str(organization.id) if organization else None,
        "viewerRole": viewer_role,
        "canManageBilling": billing_authority,
        "premiumEnforcementEnabled": settings.PREMIUM_ENFORCEMENT_ENABLED,
        "academicTerm": _serialize_term_brief(term),
        "academicSession": _serialize_session_brief(session),
        "paymentStatus": payment_status,
        "currentPeriod": (
            {"start": invoice.period_start.isoformat(), "end": invoice.period_end.isoformat()}
            if invoice is not None and invoice.period_start and invoice.period_end
            else None
        ),
        "enrollment": enrollment,
        "census": census,
        "entitlements": resolve_school_entitlements(school),
        "freeStart": _free_start_brief(school, now),
        "billing": billing,
    }


def _free_start_brief(school, now) -> dict | None:
    free_start = SchoolFreeStart.objects.filter(school=school).first()
    if free_start is None:
        return None
    return {"endsAt": free_start.ends_at.isoformat(), "active": free_start.ends_at > now}
