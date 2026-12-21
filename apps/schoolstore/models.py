"""What families owe the school store, kept apart from school fees.

Most store sales are paid at the counter and live only as the store's own sale records (sync records, see handlers.py). A sale the Finance
Office puts ON THE FAMILY'S ACCOUNT instead becomes a `StoreCharge` here: the child takes the item now and the family pays later, into its
own STORE account number (a `FamilyCollectionAccount` with purpose "store"), or at the counter.

This is deliberately a ledger of its own. School fees are `apps.receivables`; money paid into a family's fees account only ever pays fees,
and money paid into its store account only ever pays for store items - overpayments included, which become STORE credit and are only ever
used for the family's next store purchase or refunded. Nothing here is ever deleted: a charge is voided, never removed, and credit moves by
append-only entries.

Amounts are in minor units (kobo), like every bank payment. (Store prices themselves are whole naira; a charge is the price times 100.)
"""

import uuid

from django.db import models
from django.db.models import Q

from apps.schools.models import Membership, School


class ChargeStatus(models.TextChoices):
    OPEN = "open", "Owing"
    PAID = "paid", "Paid"
    VOID = "void", "Voided"


class StoreCharge(models.Model):
    """One store sale put on a family's account: what the family owes the store for it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    family = models.ForeignKey("receivables.Family", on_delete=models.PROTECT, related_name="store_charges")
    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="store_charges")
    #: The store sale's own record id (the app's "SALE-..." id) and receipt number.
    sale_id = models.CharField(max_length=64)
    receipt_number = models.CharField(max_length=20, blank=True)
    #: What was sold, as the receipt says it: "2 x Mathematics textbook, 1 x Sweater".
    description = models.CharField(max_length=300)
    amount_minor = models.BigIntegerField()
    status = models.CharField(max_length=8, choices=ChargeStatus.choices, default=ChargeStatus.OPEN)
    created_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "sale_id"], name="one_store_charge_per_sale"),
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="store_charge_amount_positive"),
            models.CheckConstraint(
                condition=Q(status="void", voided_at__isnull=False) | (~Q(status="void") & Q(voided_at__isnull=True)),
                name="store_charge_void_has_a_time",
            ),
        ]
        indexes = [models.Index(fields=["school", "family", "status"])]

    def delete(self, *args, **kwargs):
        raise models.ProtectedError("A store charge is never deleted: void it.", [self])


class SettlementKind(models.TextChoices):
    #: Paid into the family's store account (a provider-confirmed bank payment).
    BANK = "bank", "Paid into the store account"
    #: Paid at the counter, after the sale, by cash, transfer or POS.
    COUNTER = "counter", "Paid at the counter"
    #: Taken from the family's store credit (an earlier overpayment, or a voided sale's payment).
    CREDIT = "credit", "From store credit"


class StoreSettlement(models.Model):
    """Money put towards one store charge. Append-only: what a charge has been paid is the sum of these."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    family = models.ForeignKey("receivables.Family", on_delete=models.PROTECT, related_name="store_settlements")
    charge = models.ForeignKey(StoreCharge, on_delete=models.PROTECT, related_name="settlements")
    kind = models.CharField(max_length=8, choices=SettlementKind.choices)
    amount_minor = models.BigIntegerField()
    transaction = models.ForeignKey("bankconnect.BankTransaction", null=True, blank=True, on_delete=models.PROTECT, related_name="store_settlements")
    #: For a counter payment: how it was paid and its reference (empty for cash).
    method = models.CharField(max_length=20, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    recorded_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="store_settlement_amount_positive"),
            models.CheckConstraint(condition=~Q(kind="bank") | Q(transaction__isnull=False), name="store_bank_settlement_has_a_payment"),
        ]

    def delete(self, *args, **kwargs):
        raise models.ProtectedError("A store payment is never deleted.", [self])


class CreditKind(models.TextChoices):
    #: Paid into the store account beyond what the family owed the store.
    OVERPAYMENT = "overpayment", "Overpayment"
    #: What had been paid towards a sale that was then voided.
    RELEASED = "released", "Released from a voided sale"
    #: Used to pay a store charge.
    APPLIED = "applied", "Used for a purchase"
    #: Given back to the family.
    REFUNDED = "refunded", "Refunded"


CREDIT_IN = (CreditKind.OVERPAYMENT, CreditKind.RELEASED)
CREDIT_OUT = (CreditKind.APPLIED, CreditKind.REFUNDED)


class StoreCreditEntry(models.Model):
    """A family's STORE credit moving in or out. Store credit is only ever used for store purchases (or refunded), never for fees."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    family = models.ForeignKey("receivables.Family", on_delete=models.PROTECT, related_name="store_credit_entries")
    kind = models.CharField(max_length=12, choices=CreditKind.choices)
    amount_minor = models.BigIntegerField()
    transaction = models.ForeignKey("bankconnect.BankTransaction", null=True, blank=True, on_delete=models.PROTECT, related_name="store_credit_entries")
    charge = models.ForeignKey(StoreCharge, null=True, blank=True, on_delete=models.PROTECT, related_name="credit_entries")
    reason = models.CharField(max_length=300, blank=True)
    method = models.CharField(max_length=20, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    actor = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    #: Set where the same entry must never be written twice (one overpayment per bank payment).
    ref = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="store_credit_amount_positive"),
            models.UniqueConstraint(fields=["school", "ref"], condition=~Q(ref=""), name="one_store_credit_entry_per_ref"),
        ]

    def delete(self, *args, **kwargs):
        raise models.ProtectedError("A store credit entry is never deleted.", [self])


class RequestStatus(models.TextChoices):
    QUEUED = "queued", "Waiting"
    WORKING = "working", "Being made"
    DONE = "done", "Made"
    FAILED = "failed", "Could not be made"


class StoreAccountRequest(models.Model):
    """Asking the school's collection provider for a family's STORE account number. The provider is called by a job, never inside a
    database transaction; the same idempotency key is sent on every try, so a retry can never make a second account."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    family = models.ForeignKey("receivables.Family", on_delete=models.PROTECT, related_name="store_account_requests")
    connection = models.ForeignKey("bankconnect.CollectionProviderConnection", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=8, choices=RequestStatus.choices, default=RequestStatus.QUEUED)
    idempotency_key = models.CharField(max_length=80)
    attempts = models.PositiveSmallIntegerField(default=0)
    error_code = models.CharField(max_length=40, blank=True)
    error_message = models.CharField(max_length=400, blank=True)
    account = models.ForeignKey("receivables.FamilyCollectionAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["idempotency_key"], name="one_store_account_request_per_key"),
            # One request at a time per family: a second sale while the first account is being made waits for it.
            models.UniqueConstraint(
                fields=["school", "family"], condition=Q(status__in=["queued", "working"]), name="one_open_store_account_request_per_family",
            ),
        ]
