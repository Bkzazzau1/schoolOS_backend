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
    #: Answer booklets and sheets in the school's own design (print.md 5): a product's code is the design's product.
    EXAM_SHEET = "exam_sheet", "Exam sheets"
    #: PVC student ID cards in the school's ID card design, valid once the order is delivered (id_card_orders.py).
    ID_CARD = "id_card", "Plastic ID cards"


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
    # Plastic ID cards: only pupils at the school now get one.
    "not_at_school": "Not a pupil at the school now, so no ID card can be made.",
}

# -- exam sheets (print.md 5; step 10) ----------------------------------------------------------------------------

#: Blank sheets are ordered by quantity; named ones are one set for each pupil on the classes' rosters; extra sheets
#: (from the answer sheet's design) are blank, for a pupil who fills their booklet.
SHEET_BLANK, SHEET_NAMED, SHEET_EXTRA = "blank", "named", "extra"
SHEET_KINDS = (SHEET_BLANK, SHEET_NAMED, SHEET_EXTRA)
#: The product whose copies carry a booklet number.
BOOKLET = "answer_booklet"
#: At most this many in one blank order (and booklet numbers in one run: apps/designs/serials.py MAX_RUN).
MAX_SHEET_QUANTITY = 20000
#: Sets for each pupil in a named order (for each subject, when it is one set a subject).
MAX_SHEET_COPIES = 3
#: PLACEHOLDER (print.md 13): booklets in a pack. Each pack's label says its booklet numbers.
BOOKLET_PACK = 50
#: PLACEHOLDER (print.md 13): the spare added to a suggested quantity, unless settings.PRINT_SHEET_SPARE_PERCENT says.
SHEET_SPARE_PERCENT = 10
#: Pages drawn at once when making an order's sheets, so a large order never needs much memory.
SHEET_DRAW_PAGES = 400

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


# -- printers and delivery (print.md 6, 9; step 8) ---------------------------------------------------------------


class PrinterJobStatus(models.TextChoices):
    #: SkulGen offered it to the printer, who has not answered yet.
    OFFERED = "offered", "Waiting for the printer"
    ACCEPTED = "accepted", "Accepted"
    DECLINED = "declined", "Declined"
    IN_PRODUCTION = "in_production", "Printing"
    CHECKED = "checked", "Quality checked"
    DISPATCHED = "dispatched", "Dispatched"
    #: SkulGen took it back from the printer (to give it to another, say).
    WITHDRAWN = "withdrawn", "Taken back by SkulGen"


#: A job still in the printer's hands: only one per order at a time, and only these open the files.
OPEN_JOB_STATUSES = (
    PrinterJobStatus.OFFERED, PrinterJobStatus.ACCEPTED, PrinterJobStatus.IN_PRODUCTION, PrinterJobStatus.CHECKED,
)
FILE_JOB_STATUSES = (PrinterJobStatus.ACCEPTED, PrinterJobStatus.IN_PRODUCTION, PrinterJobStatus.CHECKED)


class DisputeKind(models.TextChoices):
    MISSING = "missing", "Some are missing"
    DAMAGED = "damaged", "Damaged"
    WRONG = "wrong", "Wrong cards or wrong printing"
    LATE = "late", "Not delivered"
    OTHER = "other", "Something else"


class DisputeStatus(models.TextChoices):
    OPEN = "open", "Open"
    RESOLVED = "resolved", "Resolved"


class DisputeOutcome(models.TextChoices):
    RESOLVED = "resolved", "Sorted out with the school"
    REPRINT = "reprint", "SkulGen reprints them"
    REFUND = "refund", "SkulGen returns money"
    NO_ACTION = "no_action", "Nothing to put right"


#: A printer's file link works for this long (print.md 9: short-lived links). The page makes new ones each time.
FILE_LINK_SECONDS = 10 * 60

#: The photo a printer takes at the quality check: a private media file, owned by the printer's job.
QUALITY_PHOTO_OWNER = "print_job"
QUALITY_PHOTO_CATEGORY = "print_quality_photo"
PHOTO_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}
#: A photo of what was wrong, sent with a problem the school reports: a private media file owned by the order.
PROBLEM_PHOTO_OWNER = "print_order_problem"
PROBLEM_PHOTO_CATEGORY = "print_problem_photo"
PHOTO_MAX_BYTES = 8 * 1024 * 1024

#: A job due within this many days and not yet dispatched is flagged at risk on the console board.
AT_RISK_DAYS = 1
#: A confirmed order with no printer after this many days is flagged on the board.
UNASSIGNED_DAYS = 2

MAX_DISPUTE = 2000
