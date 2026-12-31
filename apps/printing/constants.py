"""SkulGen Print orders (docs/features/print.md 6): what an order can be, the duties that let someone other than the
owner order or approve, and the limits of what the app may send."""

from django.db import models


class State(models.TextChoices):
    DRAFT = "draft", "Draft"
    AWAITING_APPROVAL = "awaiting_approval", "Waiting for approval"
    AWAITING_PAYMENT = "awaiting_payment", "Waiting for payment"
    CONFIRMED = "confirmed", "Confirmed"
    ASSIGNED = "assigned", "With a printer"
    IN_PRODUCTION = "in_production", "Being printed"
    QUALITY_CHECK = "quality_check", "Being checked"
    DISPATCHED = "dispatched", "On its way"
    DELIVERED = "delivered", "Delivered"
    CLOSED = "closed", "Closed"
    CANCELLED = "cancelled", "Cancelled"
    ON_HOLD = "on_hold", "On hold"
    DISPUTED = "disputed", "Problem reported"


class FilesStatus(models.TextChoices):
    NONE = "none", "Not made yet"
    MAKING = "making", "Being made"
    READY = "ready", "Ready to check"
    FAILED = "failed", "Could not be made"


class ProductKind(models.TextChoices):
    #: Printed from the released report cards of the classes chosen.
    REPORT_CARD = "report_card", "Report cards"


class ReprintReason(models.TextChoices):
    PRINTER_ERROR = "printer_error", "The printer made a mistake"
    SCHOOL_ERROR = "school_error", "The school made a mistake"
    DELIVERY_DAMAGE = "delivery_damage", "Damaged in delivery"


class JobStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    RETRY = "retry", "Waiting to try again"
    SUCCEEDED = "succeeded", "Done"
    FAILED = "failed", "Failed"


#: Duties the owner gives in Jobs & Delegation (apps/owner/jobs/constants.py): to prepare orders (a principal, say)
#: and to approve them (an administrator, say). The owner always may.
ORDER_DUTY = "printing.order"
APPROVE_DUTY = "printing.approve"
#: And to pay approved orders (a finance officer, or an administrator).
PAY_DUTY = "printing.pay"

#: What the check before ordering finds (print.md 4.2). Each must be fixed, or the pupil left out on purpose.
PROBLEMS = {
    "no_released_card": "There is no released report card for this term.",
    "missing_scores": "A subject has no score.",
    "missing_comments": "A comment is missing.",
    "missing_photo": "There is no passport photograph, and the design shows one.",
}

MAX_REASON = 300
MAX_NOTE = 500
MAX_CLASSES = 60
MAX_REQUEST_ID = 64

#: The files a printer receives are private media files of this category, owned by the order.
MEDIA_CATEGORY = "print_file"
MEDIA_OWNER = "print_order"
#: A class's cards go in one file, split into parts only when one file would pass this.
FILE_PART_MAX_BYTES = 20 * 1024 * 1024

#: The background work that makes the files (jobs.py): how long a worker holds one, and how it backs off.
LEASE_SECONDS = 30 * 60
BACKOFF_SECONDS = (60, 300, 900, 3600)
MAX_ATTEMPTS = 5


# -- paying (print.md 7) -----------------------------------------------------------------------------------------


class PaymentMethod(models.TextChoices):
    #: Online, through SkulGen's own Paystack account (never a school's).
    PAYSTACK = "paystack", "Paystack"
    #: A bank transfer to SkulGen; the school uploads the proof and SkulGen staff check it.
    TRANSFER = "transfer", "Bank transfer"


class PaymentStatus(models.TextChoices):
    INITIALIZED = "initialized", "Starting"
    PENDING = "pending", "Waiting for the payment"
    AWAITING_CHECK = "awaiting_check", "Waiting for SkulGen to check it"
    SUCCEEDED = "succeeded", "Paid"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"
    REJECTED = "rejected", "Not accepted"


class PaymentPart(models.TextChoices):
    #: What is due before the order is confirmed (PRINT_DEPOSIT_PERCENT of the total).
    DEPOSIT = "deposit", "Deposit"
    #: Everything still unpaid: the whole total at once, or the balance after the deposit.
    FULL = "full", "Everything still due"


#: Our own references, so the Paystack webhook sends a print payment here and never to a subscription bill
#: (apps/billing/payment_routes.py). Subscription references start "sos-".
PAYSTACK_PREFIX = "skp-"
TRANSFER_PREFIX = "skt-"

#: The school pays while the order waits for payment, and the balance any time after. (An order goes out only once
#: the balance is paid, unless SkulGen let it go without: then the school can still pay what it owes.)
PAYABLE_STATES = frozenset({
    State.AWAITING_PAYMENT, State.CONFIRMED, State.ASSIGNED, State.IN_PRODUCTION, State.QUALITY_CHECK,
    State.DISPATCHED, State.DELIVERED,
})

#: The proof of a bank transfer is a private media file of this category, owned by the order's payments (not the
#: order itself, whose files hold pupils' report cards).
PROOF_OWNER = "print_order_payment"
PROOF_CATEGORY = "print_payment_proof"
PROOF_TYPES = frozenset({"application/pdf", "image/jpeg", "image/png"})
PROOF_MAX_BYTES = 10 * 1024 * 1024
