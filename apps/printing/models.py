"""SkulGen Print orders (docs/features/print.md 6, 11).

A school buys printing from SkulGen: this is not `apps/schoolstore`, which sells to families. Amounts are whole kobo
(`*_minor`), like apps/billing. The printer's cost is kept beside each price and is never sent to a school.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.media.models import MediaAsset
from apps.schools.models import Membership, School

from .constants import (
    FilesStatus, JobStatus, PaymentMethod, PaymentPart, PaymentStatus, ProductKind, ReprintReason, State,
)


class PrintProduct(models.Model):
    """Something a school can order, with the choices it makes (paper, say). SkulGen staff keep the list."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=32, choices=ProductKind.choices)
    #: {"paper": {"label": "Paper", "choices": {"standard": "Standard paper", ...}, "default": "standard"}}
    options = models.JSONField(default=dict, blank=True)
    #: What one of it is called on a price: "card".
    unit = models.CharField(max_length=40, default="card")
    minimum_quantity = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PrintPriceBand(models.Model):
    """One price of a product, for one set of choices and a range of quantities, from a date. A new price is a new
    band with a later start date, so what was charged before stays on record; an order copies its price when it is
    approved, so changing a band never changes an order."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(PrintProduct, on_delete=models.PROTECT, related_name="bands")
    #: The choices this price is for, as pricing.options_key writes them ("paper=premium"); "" when it has none.
    options_key = models.CharField(max_length=200, blank=True)
    min_quantity = models.PositiveIntegerField()
    #: None: no upper limit.
    max_quantity = models.PositiveIntegerField(null=True, blank=True)
    unit_price_minor = models.BigIntegerField()
    #: What SkulGen pays the printer for one. Never sent to a school.
    unit_cost_minor = models.BigIntegerField(default=0)
    setup_minor = models.BigIntegerField(default=0)
    delivery_minor = models.BigIntegerField(default=0)
    #: Added to the order (before delivery) when the school asks for it sooner.
    rush_percent = models.PositiveSmallIntegerField(default=0)
    currency = models.CharField(max_length=3, default="NGN")
    starts_on = models.DateField()
    #: Not a real price yet: the team has not set prices (print.md 13). Nobody may pay one (step 7).
    placeholder = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["product", "options_key", "-starts_on", "min_quantity"]
        constraints = [
            models.CheckConstraint(condition=Q(min_quantity__gte=1), name="print_band_min_quantity_positive"),
            models.CheckConstraint(
                condition=Q(max_quantity__isnull=True) | Q(max_quantity__gte=models.F("min_quantity")),
                name="print_band_range_in_order",
            ),
            models.CheckConstraint(
                condition=Q(unit_price_minor__gte=0) & Q(unit_cost_minor__gte=0) & Q(setup_minor__gte=0)
                & Q(delivery_minor__gte=0) & Q(rush_percent__lte=100),
                name="print_band_amounts_sensible",
            ),
        ]
        indexes = [models.Index(fields=["product", "options_key", "starts_on"], name="print_band_lookup")]

    def __str__(self):
        top = self.max_quantity or "+"
        return f"{self.product.code} [{self.options_key or 'any'}] {self.min_quantity}-{top} from {self.starts_on}"


class PrintServiceSetting(models.Model):
    """SkulGen Print's own settings, one row (pk 1), changed by SkulGen staff on the console's Print board."""

    #: An order for a term should be approved this many days before the school's term ends (timing.py).
    deadline_days = models.PositiveSmallIntegerField(default=14)
    #: Days from a printer sending an order out to its arriving, for the estimate.
    delivery_days = models.PositiveSmallIntegerField(default=3)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    changed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Order {self.deadline_days} days before term ends; delivery {self.delivery_days} days"


class PrintSchoolSetting(models.Model):
    """Whether a school may order printing at all. Off until SkulGen turns it on (print.md 11: `print_enabled`)."""

    school = models.OneToOneField(School, on_delete=models.CASCADE, primary_key=True, related_name="+")
    enabled = models.BooleanField(default=False)
    #: The next order number: PR-00001, PR-00002, ...
    next_number = models.PositiveIntegerField(default=1)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    changed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.school_id}: {'on' if self.enabled else 'off'}"


class PrintOrder(models.Model):
    """One order. Its state changes only through states.move, which records every change as an event."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=20)
    product = models.ForeignKey(PrintProduct, on_delete=models.PROTECT, related_name="orders")
    state = models.CharField(max_length=24, choices=State.choices, default=State.DRAFT)
    #: Where an order on hold goes back to.
    held_from = models.CharField(max_length=24, choices=State.choices, blank=True)
    #: The choices made, with every default filled in, and the key its price is looked up by.
    options = models.JSONField(default=dict, blank=True)
    options_key = models.CharField(max_length=200, blank=True)
    rush = models.BooleanField(default=False)
    note = models.TextField(blank=True)
    #: What a report card order is printed from. Names are kept as they were when the order was made.
    term_id = models.CharField(max_length=128, blank=True)
    term_name = models.CharField(max_length=80, blank=True)
    session_name = models.CharField(max_length=120, blank=True)
    #: The day the school's term ends, copied when the order is checked: its deadline is counted back from it.
    term_ends_on = models.DateField(null=True, blank=True)
    #: [{"id", "name"}] in the order the school chose them; for exam sheets one set a subject, also "subjects".
    classes = models.JSONField(default=list, blank=True)
    #: How many are printed: the pupils in the order and not left out. For exam sheets, the sheets (or booklets):
    #: what the school asked for when they are blank, the pupils' sets when they are named.
    quantity = models.PositiveIntegerField(default=0)
    #: Exam sheets (print.md 5): "blank" or "named" ("" for report cards).
    sheet_kind = models.CharField(max_length=8, blank=True)
    #: The section whose design a blank order prints with ("" for the school's own).
    sheet_section = models.CharField(max_length=60, blank=True)
    #: Printed in the subject box of every sheet, unless there is one set for each of the class's subjects.
    sheet_subject = models.CharField(max_length=60, blank=True)
    sheet_per_subject = models.BooleanField(default=False)
    #: Sets for each pupil (for each subject, when per subject), in a named order.
    sheet_copies = models.PositiveSmallIntegerField(default=1)
    #: The booklet numbers the order's booklets carry, first and last, once its files are made.
    serial_first = models.PositiveIntegerField(null=True, blank=True)
    serial_last = models.PositiveIntegerField(null=True, blank=True)
    #: The app's id for the request that made it, so tapping twice makes one order.
    request_id = models.CharField(max_length=64)
    created_by = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    #: The files the printer will print: made when the order is sent for approval (jobs.py), again each round.
    files_status = models.CharField(max_length=12, choices=FilesStatus.choices, default=FilesStatus.NONE)
    files_round = models.PositiveIntegerField(default=0)
    files_error = models.CharField(max_length=300, blank=True)
    submitted_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)

    #: The price, copied from its band when the order is approved, and never changed by a later price.
    price_band = models.ForeignKey(PrintPriceBand, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3, blank=True)
    unit_price_minor = models.BigIntegerField(null=True, blank=True)
    setup_minor = models.BigIntegerField(null=True, blank=True)
    delivery_minor = models.BigIntegerField(null=True, blank=True)
    rush_minor = models.BigIntegerField(null=True, blank=True)
    #: Only SkulGen staff give a discount.
    discount_minor = models.BigIntegerField(default=0)
    total_minor = models.BigIntegerField(null=True, blank=True)
    deposit_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    deposit_minor = models.BigIntegerField(null=True, blank=True)
    #: The printer's cost of the whole order. Never sent to a school.
    cost_minor = models.BigIntegerField(null=True, blank=True)
    prices_placeholder = models.BooleanField(default=False)
    #: The school's package for the term that covered part of the order when it was approved, and how many of the
    #: order it covered (packages.py): those were not charged. Cleared when the approval is taken back.
    package = models.ForeignKey("printing.PrintSchoolPackage", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="orders")
    included_quantity = models.PositiveIntegerField(default=0)
    approved_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)

    #: Money received towards the order (payments.py): only a payment that succeeded adds to it.
    paid_minor = models.BigIntegerField(default=0)
    #: SkulGen staff may confirm an order without its deposit, or send it out before the balance is paid, always
    #: saying why (print.md 7). Who did it, and when, is in the order's history.
    deposit_waived_reason = models.CharField(max_length=300, blank=True)
    balance_waived_reason = models.CharField(max_length=300, blank=True)

    #: A reprint is a new order linked to the one it reprints.
    reprint_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reprints")
    reprint_reason = models.CharField(max_length=24, choices=ReprintReason.choices, blank=True)
    #: The pupils a reprint is for (their student ids); the rest of its classes are left out (reprints.py).
    reprint_pupils = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["school", "reference"], name="print_order_reference_once"),
            models.UniqueConstraint(fields=["school", "request_id"], name="print_order_one_per_request"),
            models.CheckConstraint(condition=Q(discount_minor__gte=0), name="print_order_discount_not_negative"),
            models.CheckConstraint(condition=Q(paid_minor__gte=0), name="print_order_paid_not_negative"),
        ]
        indexes = [models.Index(fields=["school", "state"], name="print_order_school_state")]

    def __str__(self):
        return f"{self.reference} ({self.state})"


class PrintOrderItem(models.Model):
    """One pupil in a report card order: printed, or left out on purpose (who did it and why stays here)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(PrintOrder, on_delete=models.CASCADE, related_name="items")
    class_id = models.CharField(max_length=128)
    class_name = models.CharField(max_length=120)
    student_id = models.CharField(max_length=64)
    student_name = models.CharField(max_length=300)
    admission_number = models.CharField(max_length=80, blank=True)
    #: The pupil's report card for the term; "" when they have none.
    card_id = models.CharField(max_length=128, blank=True)
    #: What the last check found (codes from constants.PROBLEMS).
    problems = models.JSONField(default=list, blank=True)
    left_out = models.BooleanField(default=False)
    left_out_reason = models.CharField(max_length=300, blank=True)
    left_out_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    left_out_at = models.DateTimeField(null=True, blank=True)
    #: Its place in the class's file (the class's roster order).
    position = models.PositiveIntegerField(default=0)
    #: The frozen copy printed (an apps/designs IssuedDocument) and the card's version in it, once the files are made.
    issued_document_id = models.CharField(max_length=64, blank=True)
    card_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["order", "position"]
        constraints = [models.UniqueConstraint(fields=["order", "student_id"], name="print_item_pupil_once")]

    @property
    def printed(self) -> bool:
        return not self.left_out


class PrintOrderEvent(models.Model):
    """What happened to an order, by whom, when and why. Never changed or deleted."""

    id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(PrintOrder, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=40)
    from_state = models.CharField(max_length=24, blank=True)
    to_state = models.CharField(max_length=24, blank=True)
    actor = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    #: SkulGen staff (the console), when it was them.
    staff_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    #: A partner printer's login (their portal), when it was them. The school sees "SkulGen" for both.
    printer_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(blank=True)
    detail = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["order", "at", "id"]

    def save(self, *args, **kwargs):
        if self.pk is not None and PrintOrderEvent.objects.filter(pk=self.pk).exists():
            raise ValueError("An order's history is never changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("An order's history is never deleted.")


class PrintFile(models.Model):
    """One file the printer prints: one class's report cards, in the class's order (or one part of them, when a
    single file would be too large). Made once per round and never changed."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(PrintOrder, on_delete=models.PROTECT, related_name="files")
    round = models.PositiveIntegerField()
    class_id = models.CharField(max_length=128)
    class_name = models.CharField(max_length=120)
    part = models.PositiveSmallIntegerField(default=1)
    parts = models.PositiveSmallIntegerField(default=1)
    #: How many cards and pages are in it.
    copies = models.PositiveIntegerField()
    pages = models.PositiveIntegerField()
    #: How many times the printer prints the file: blank sheets are one copy, printed as many times as were ordered.
    runs = models.PositiveIntegerField(default=1)
    #: The booklet numbers in it, first and last ("" when it has none).
    first_serial = models.CharField(max_length=12, blank=True)
    last_serial = models.CharField(max_length=12, blank=True)
    #: What it is: the sheets themselves, or the labels for the packs of booklets.
    contents = models.CharField(max_length=12, default="print")
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="+")
    sha256 = models.CharField(max_length=64)
    byte_size = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["order", "round", "created_at", "part"]
        constraints = [
            models.UniqueConstraint(fields=["order", "round", "class_id", "part"], name="print_file_once"),
        ]


class PrintFileJob(models.Model):
    """Making an order's files in the background (`manage.py run_print_jobs`), with the claim, lease and backoff
    of apps/media/jobs.py. One job for each round of files."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    order = models.ForeignKey(PrintOrder, on_delete=models.CASCADE, related_name="jobs")
    round = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=JobStatus.choices, default=JobStatus.QUEUED)
    idempotency_key = models.CharField(max_length=80, unique=True)
    run_after = models.DateTimeField(default=timezone.now)
    lease_until = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["run_after", "created_at"]
        indexes = [models.Index(fields=["status", "run_after"], name="print_job_due")]

    def __str__(self):
        return f"files round {self.round} of {self.order_id}: {self.status}"


class PrintPayment(models.Model):
    """Money towards one order (print.md 7): online through SkulGen's own Paystack account, or a bank transfer
    SkulGen staff check against the proof the school uploaded. It is never a subscription payment (apps/billing) and
    never school fees (apps/bankconnect, apps/smartcollect, apps/mandates).

    The amount is set by the server when the payment starts, from the order's approved price; the app never sends
    one. Only a payment that succeeded counts, and it counts once (payments.settle_paystack)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(PrintOrder, on_delete=models.PROTECT, related_name="payments")
    #: "skp-..." (Paystack) or "skt-..." (a transfer): our own, so a webhook can never reach a subscription bill.
    reference = models.CharField(max_length=64, unique=True)
    method = models.CharField(max_length=12, choices=PaymentMethod.choices)
    part = models.CharField(max_length=12, choices=PaymentPart.choices)
    status = models.CharField(max_length=16, choices=PaymentStatus.choices, default=PaymentStatus.INITIALIZED)
    amount_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    #: Paystack's checkout, while it is open.
    checkout_url = models.URLField(max_length=500, blank=True)
    access_code = models.CharField(max_length=128, blank=True)
    provider_transaction_id = models.CharField(max_length=128, blank=True)
    provider_detail = models.JSONField(default=dict, blank=True)
    failure_message = models.CharField(max_length=250, blank=True)
    #: A transfer's proof (a private media file, category print_payment_proof) and the school's note on it.
    proof = models.ForeignKey(MediaAsset, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    note = models.CharField(max_length=500, blank=True)
    initiated_by = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    #: The SkulGen staff member who accepted or refused a transfer, and what they said.
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    check_note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="print_payment_amount_positive"),
        ]
        indexes = [models.Index(fields=["method", "status"], name="print_payment_method_status")]

    def __str__(self):
        return f"{self.reference} ({self.status})"


# Partner printers, their jobs, downloads and disputes live in their own module (step 8).
from .partner_models import PrintDispute, PrintFileDownload, PrintJob, PrintPartner, PrintPartnerUser  # noqa: E402,F401

# Packages and what a school's term includes live in their own module (step 11).
from .package_models import PrintPackage, PrintPackageItem, PrintSchoolPackage  # noqa: E402,F401
