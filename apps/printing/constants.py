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
