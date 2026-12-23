"""The school store's own ledger: sales put on a family's account, what paid them, and the family's store credit.

The rules, each enforced here:

* Money paid into a family's STORE account only ever pays store charges; what is left over is STORE credit, used only for the family's
  next store purchase or refunded. School fees never see it, and store charges never see fee money (see apps.receivables).
* A charge is never paid more than it costs, and a payment is never put towards anything twice: settling the same bank payment again
  does nothing.
* Nothing is deleted. A charge is voided (what had been paid towards it becomes store credit); credit moves by append-only entries.
* Every change that touches what a family owes the store also brings its store account into line: ACTIVE while it owes, DORMANT when not.
"""

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.financeledger.constants import PAYMENT_METHODS
from apps.receivables.models import AccountPurpose, AccountStatus, Family, FamilyCollectionAccount
from apps.receivables.permissions import can_operate_receivables

from .models import CREDIT_IN, CREDIT_OUT, ChargeStatus, CreditKind, SettlementKind, StoreCharge, StoreCreditEntry, StoreSettlement

N = 100  # kobo in a naira: store prices are whole naira, bank payments are in kobo


class StoreRefused(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class StorePosition:
    charged_minor: int
    paid_minor: int
    outstanding_minor: int
    credit_minor: int
    open_charges: int


def _sum(queryset) -> int:
    return queryset.aggregate(total=Sum("amount_minor"))["total"] or 0


def paid(charge: StoreCharge) -> int:
    return _sum(StoreSettlement.objects.filter(charge=charge))


def outstanding(charge: StoreCharge) -> int:
    return 0 if charge.status == ChargeStatus.VOID else max(charge.amount_minor - paid(charge), 0)


def credit_balance(family: Family) -> int:
    entries = StoreCreditEntry.objects.filter(family=family)
    return _sum(entries.filter(kind__in=CREDIT_IN)) - _sum(entries.filter(kind__in=CREDIT_OUT))


def position(family: Family) -> StorePosition:
    charges = list(StoreCharge.objects.filter(family=family).exclude(status=ChargeStatus.VOID))
    paid_by = {
        row["charge_id"]: row["total"]
        for row in StoreSettlement.objects.filter(charge__in=charges).values("charge_id").annotate(total=Sum("amount_minor"))
    }
    charged = sum(c.amount_minor for c in charges)
    paid_total = sum(min(paid_by.get(c.id, 0), c.amount_minor) for c in charges)
    return StorePosition(
        charged_minor=charged, paid_minor=paid_total, outstanding_minor=charged - paid_total, credit_minor=credit_balance(family),
        open_charges=sum(1 for c in charges if c.status == ChargeStatus.OPEN),
    )


def _lock(family: Family) -> Family:
    return Family.objects.select_for_update().get(pk=family.pk)


def _open_in_order(family: Family) -> list[StoreCharge]:
    return list(StoreCharge.objects.select_for_update().filter(family=family, status=ChargeStatus.OPEN).order_by("created_at", "id"))


def _settle(charge: StoreCharge, amount: int, kind: str, *, transaction_row=None, method: str = "", reference: str = "", actor=None) -> StoreSettlement:
    settlement = StoreSettlement.objects.create(
        school=charge.school, family=charge.family, charge=charge, kind=kind, amount_minor=amount, transaction=transaction_row,
        method=method, reference=reference, recorded_by=actor,
    )
    if outstanding(charge) == 0:
        charge.status = ChargeStatus.PAID
        charge.save(update_fields=["status"])
        from . import orders

        charge_id = charge.id
        transaction.on_commit(lambda: orders.charge_paid(charge_id))  # a parent's order is now ready to collect: tell them
    return settlement


def _apply_credit(family: Family, *, actor=None) -> int:
    """Use the family's store credit for what it owes the store, oldest first."""
    available = credit_balance(family)
    used = 0
    for charge in _open_in_order(family):
        if available <= 0:
            break
        take = min(outstanding(charge), available)
        if take <= 0:
            continue
        StoreCreditEntry.objects.create(
            school=charge.school, family=family, kind=CreditKind.APPLIED, amount_minor=take, charge=charge, actor=actor,
            reason=f"Used for receipt {charge.receipt_number}".strip(),
        )
        _settle(charge, take, SettlementKind.CREDIT, actor=actor)
        available -= take
        used += take
    return used


def sync_account(family: Family, *, actor=None) -> None:
    """Bring the family's store account into line with what it owes the store."""
    from apps.receivables import collection_accounts

    owes = position(family).outstanding_minor > 0
    for account in FamilyCollectionAccount.objects.select_for_update().select_related("connection").filter(
        family=family, purpose=AccountPurpose.STORE, status__in=(AccountStatus.ACTIVE, AccountStatus.DORMANT, AccountStatus.SETTLED),
    ):
        if owes and account.status != AccountStatus.ACTIVE:
            collection_accounts.set_state(account, AccountStatus.ACTIVE, actor=actor, why="The family owes the school store")
        elif not owes and account.status == AccountStatus.ACTIVE:
            if account.connection_id and not account.connection.is_active_provider:
                # Made with a provider the school has since moved away from: retired now that nothing is owed on it.
                from apps.smartcollect import lifecycle

                lifecycle.begin_close(account, actor=actor, reason="Retired when the school changed its collection provider.")
            else:
                collection_accounts.set_state(account, AccountStatus.DORMANT, actor=actor, why="The family owes the school store nothing")


# -- putting a sale on the family's account -----------------------------------------------------------------


def family_for_purchase(school, student, *, actor=None) -> Family:
    """The family that pays for what `student` takes from the store on account, made if the student has none yet. Only at a school
    that collects through a provider (or for a family that already has its store account): the family needs a number to pay into."""
    from apps.receivables import collection_accounts, families

    from .accounts import active_connection

    family = families.family_of(student)
    has_account = family is not None and collection_accounts.live_account(family, AccountPurpose.STORE) is not None
    if not has_account and active_connection(school) is None:
        raise StoreRefused(
            "Connect a collection provider (Paystack or Monnify) before putting a sale on a family's account: the family needs an "
            "account number to pay into.",
            "no_provider",
        )
    if family is None:
        family, _ = families.ensure_family_for_student(school, student, actor=actor)
    if family.status != "active" or family.merged_into_id:
        raise StoreRefused("This student's family is closed, so nothing can go on its account.", "family_closed")
    return family


@transaction.atomic
def put_on_account(*, family: Family, student, sale_id: str, receipt_number: str, description: str, amount_minor: int, actor) -> StoreCharge:
    """Record a store sale the family will pay for later, use any store credit it has, and ask for its store account if it has none."""
    family = _lock(family)
    charge = StoreCharge.objects.create(
        school=family.school, family=family, student=student, sale_id=sale_id, receipt_number=receipt_number[:20],
        description=description[:300], amount_minor=amount_minor, created_by=actor,
    )
    _apply_credit(family, actor=actor)
    from . import accounts

    accounts.ensure_account(family)
    sync_account(family, actor=actor)
    _audit(family.school, "store_charge_created", actor, family=str(family.id), charge=str(charge.id), sale=sale_id, amount_minor=amount_minor)
    return charge


@transaction.atomic
def void_for_sale(school, sale_id: str, *, reason: str, actor) -> StoreCharge | None:
    """The sale behind a charge was voided: the charge is voided too, and anything already paid towards it becomes store credit."""
    charge = StoreCharge.objects.filter(school=school, sale_id=sale_id).first()
    if charge is None:
        return None
    family = _lock(charge.family)
    charge = StoreCharge.objects.select_for_update().get(pk=charge.pk)
    if charge.status == ChargeStatus.VOID:
        return charge
    already = min(paid(charge), charge.amount_minor)
    charge.status, charge.voided_at, charge.void_reason = ChargeStatus.VOID, timezone.now(), reason[:300]
    charge.save(update_fields=["status", "voided_at", "void_reason"])
    if already:
        StoreCreditEntry.objects.create(
            school=school, family=family, kind=CreditKind.RELEASED, amount_minor=already, charge=charge, actor=actor,
            reason=f"Receipt {charge.receipt_number} was voided".strip(),
        )
        _apply_credit(family, actor=actor)
    sync_account(family, actor=actor)
    _audit(school, "store_charge_voided", actor, family=str(family.id), charge=str(charge.id), released_minor=already, reason=reason)
    return charge


# -- money coming in ------------------------------------------------------------------------------------------


@transaction.atomic
def settle_bank_payment(tx, family: Family) -> int:
    """A provider-confirmed payment into the family's STORE account: pay its store charges, oldest first, and keep the rest as store credit.
    Returns what went to charges. Doing it again for the same payment does nothing."""
    family = _lock(family)
    if StoreSettlement.objects.filter(transaction=tx).exists() or StoreCreditEntry.objects.filter(transaction=tx).exists():
        return 0
    remaining = tx.amount_minor
    applied = 0
    for charge in _open_in_order(family):
        if remaining <= 0:
            break
        take = min(outstanding(charge), remaining)
        if take <= 0:
            continue
        _settle(charge, take, SettlementKind.BANK, transaction_row=tx)
        remaining -= take
        applied += take
    if remaining > 0:
        StoreCreditEntry.objects.create(
            school=family.school, family=family, kind=CreditKind.OVERPAYMENT, amount_minor=remaining, transaction=tx,
            reason="Paid into the store account beyond what was owed", ref=f"store-overpay:{tx.id}",
        )
    sync_account(family)
    _audit(family.school, "store_payment_received", None, family=str(family.id), transaction=str(tx.id), applied_minor=applied, credit_minor=remaining)
    return applied


def _method(method, reference) -> tuple[str, str]:
    method = str(method or "").strip()
    if method not in PAYMENT_METHODS:
        raise StoreRefused(f"Choose how it was paid: {', '.join(PAYMENT_METHODS)}.", "invalid_method")
    reference = " ".join(str(reference or "").split())[:80]
    if method != "Cash" and not reference:
        raise StoreRefused("Enter the reference so the payment can be reconciled.", "reference_required")
    return method, reference


def _require(actor, school) -> None:
    if actor is None or actor.school_id != school.id or not can_operate_receivables(actor):
        raise StoreRefused("Only the owner or the Finance Office can do this.", "not_authorised")


def on_campus(actor, family_id) -> None:
    """Someone the owner limited to one campus works only with that campus's families (apps.owner.jobs.campus)."""
    from apps.owner.jobs import campus

    if not campus.sees_family(actor, family_id):
        raise StoreRefused("That family was not found.", "not_found")


def _naira(value) -> int:
    try:
        amount = int(value)
    except (TypeError, ValueError):
        raise StoreRefused("Enter the amount in naira, as a whole number.", "invalid_amount")
    if amount <= 0:
        raise StoreRefused("Enter an amount above zero.", "invalid_amount")
    return amount * N


@transaction.atomic
def record_counter_payment(actor, charge_id, *, amount_naira, method, reference="") -> StoreSettlement:
    """The family paid for something it took on account at the counter instead (cash, transfer or POS)."""
    charge = StoreCharge.objects.filter(school=actor.school if actor else None, id=charge_id).first()
    if charge is None:
        raise StoreRefused("That sale was not found.", "not_found")
    _require(actor, charge.school)
    on_campus(actor, charge.family_id)
    method, reference = _method(method, reference)
    amount = _naira(amount_naira)
    _lock(charge.family)
    charge = StoreCharge.objects.select_for_update().get(pk=charge.pk)
    if charge.status != ChargeStatus.OPEN:
        raise StoreRefused("Nothing is owed on this sale.", "not_owing")
    owed = outstanding(charge)
    if amount > owed:
        raise StoreRefused(f"Only \u20a6{owed // N:,} is owed on this sale.", "too_much")
    settlement = _settle(charge, amount, SettlementKind.COUNTER, method=method, reference=reference, actor=actor)
    sync_account(charge.family, actor=actor)
    _audit(charge.school, "store_counter_payment", actor, family=str(charge.family_id), charge=str(charge.id), amount_minor=amount, method=method)
    return settlement


@transaction.atomic
def refund_credit(actor, family_id, *, amount_naira, method, reference="", reason="") -> StoreCreditEntry:
    """Give a family back store credit it will not use."""
    family = Family.objects.filter(school=actor.school if actor else None, id=family_id).first()
    if family is None:
        raise StoreRefused("That family was not found.", "not_found")
    _require(actor, family.school)
    on_campus(actor, family.id)
    method, reference = _method(method, reference)
    amount = _naira(amount_naira)
    reason = " ".join(str(reason or "").split())[:300]
    if not reason:
        raise StoreRefused("Say why the credit is being refunded.", "reason_required")
    family = _lock(family)
    available = credit_balance(family)
    if amount > available:
        raise StoreRefused(f"The family has only \u20a6{available // N:,} of store credit.", "too_much")
    entry = StoreCreditEntry.objects.create(
        school=family.school, family=family, kind=CreditKind.REFUNDED, amount_minor=amount, actor=actor, reason=reason, method=method,
        reference=reference,
    )
    _audit(family.school, "store_credit_refunded", actor, family=str(family.id), amount_minor=amount, method=method, reason=reason)
    return entry


# -- families merged ------------------------------------------------------------------------------------------


def move_family(source: Family, into: Family) -> dict:
    """Two families became one (apps.receivables.merging): what the source owed the store, paid it, and holds as store credit is now the
    survivor's. Called inside the merge's own transaction."""
    from .models import RequestStatus, StoreAccountRequest, StoreOrder

    moved = {
        "storeCharges": StoreCharge.objects.filter(family=source).update(family=into),
        "storeOrders": StoreOrder.objects.filter(family=source).update(family=into),
        "storeSettlements": StoreSettlement.objects.filter(family=source).update(family=into),
        "storeCreditEntries": StoreCreditEntry.objects.filter(family=source).update(family=into),
    }
    StoreAccountRequest.objects.filter(family=source, status__in=(RequestStatus.QUEUED, RequestStatus.WORKING)).update(
        status=RequestStatus.FAILED, error_code="family_merged", error_message="The family was merged into another before its account was made.",
    )
    _apply_credit(into)
    from . import accounts

    if position(into).outstanding_minor > 0:
        accounts.ensure_account(into)
    sync_account(into)
    return moved


def _audit(school, kind: str, actor, **detail) -> None:
    from apps.receivables import audit

    audit.record(school, kind, actor=actor, **detail)


# -- what a family and the Finance Office are shown --------------------------------------------------------------------------


def charge_row(charge: StoreCharge, paid_minor: int) -> dict:
    owed = 0 if charge.status == ChargeStatus.VOID else max(charge.amount_minor - paid_minor, 0)
    return {
        "id": str(charge.id), "saleId": charge.sale_id, "receiptNumber": charge.receipt_number, "studentId": str(charge.student_id),
        "studentName": charge.student.full_name, "description": charge.description, "amountMinor": charge.amount_minor,
        "paidMinor": min(paid_minor, charge.amount_minor), "outstandingMinor": owed, "status": charge.status,
        "createdAt": charge.created_at.isoformat(), "voidReason": charge.void_reason,
    }


def statement(family: Family, *, staff: bool = False, limit: int = 50) -> dict:
    """What the family owes the school store, item by item, its store credit, and its store account. Always separate from fees."""
    from apps.receivables.statements import collection_account_facts

    charges = list(StoreCharge.objects.select_related("student").filter(family=family).order_by("-created_at", "-id")[:limit])
    paid_by = {
        row["charge_id"]: row["total"]
        for row in StoreSettlement.objects.filter(charge__in=charges).values("charge_id").annotate(total=Sum("amount_minor"))
    }
    now = position(family)
    body = {
        "outstandingMinor": now.outstanding_minor, "creditMinor": now.credit_minor, "openCharges": now.open_charges,
        "charges": [charge_row(c, paid_by.get(c.id, 0)) for c in charges],
        "accounts": [a for a in collection_account_facts(family) if a["purpose"] == AccountPurpose.STORE],
    }
    if staff:
        from .accounts import latest_request

        request = latest_request(family)
        body["accountRequest"] = (
            {"status": request.status, "errorMessage": request.error_message, "attempts": request.attempts, "updatedAt": request.updated_at.isoformat()}
            if request else None
        )
    return body
