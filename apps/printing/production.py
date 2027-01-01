"""An order with its printer (print.md 6, 9; step 8).

1. SkulGen staff give a confirmed order to a partner printer, with the day it must go out by and any packing note
   (`assign`). The order is now with a printer; the printer is told by email.
2. The printer accepts it or declines it, saying why (`accept`, `decline`). Declined, the order waits for another.
3. They start printing (`start`), check the result with a photo (`quality_checked`), and send it out
   (`dispatched`). The order goes out only once it is paid for (states.py), so the printer is told to hold it
   until SkulGen clears it, never why.
4. SkulGen may take a job back before printing starts (`withdraw`), and may do any of the printer's steps for them
   (a printer who phoned in), recorded as SkulGen's.

The printer sees the files only while the job is theirs and being worked on, through links that last
FILE_LINK_SECONDS, and every opening is recorded (`file_link`, `open_file`). They never see the school's price,
SkulGen's margin or a list of pupils.
"""

import logging
from datetime import date, timedelta

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.core.errors import Rejected
from apps.media.generated import store_generated
from apps.media.storage import get_storage
from apps.media.uploads import MediaError
from apps.media.validation import UploadRefused, check_signature

from . import access, partners, states
from .constants import (
    AT_RISK_DAYS, FILE_JOB_STATUSES, FILE_LINK_SECONDS, MAX_NOTE, MAX_REASON, OPEN_JOB_STATUSES, PHOTO_MAX_BYTES,
    PHOTO_TYPES, QUALITY_PHOTO_CATEGORY, QUALITY_PHOTO_OWNER, UNASSIGNED_DAYS, PaymentStatus, PrinterJobStatus, State,
)
from .models import PrintFile, PrintFileDownload, PrintJob, PrintOrder, PrintPartner

logger = logging.getLogger(__name__)

_SALT = "printing.file-link"
_MAX_FILE_BYTES = 25 * 1024 * 1024
#: While the order is in one of these, its printer may open the files. On hold or cancelled, they close.
_FILES_OPEN_WHILE = (State.ASSIGNED, State.IN_PRODUCTION, State.QUALITY_CHECK)


def _text(value, limit: int) -> str:
    value = " ".join(str(value or "").split())
    if len(value) > limit:
        raise Rejected("That is too long.")
    return value


def locked_order(order_id) -> PrintOrder:
    try:
        return PrintOrder.objects.select_for_update().select_related("product", "school").get(id=order_id)
    except (PrintOrder.DoesNotExist, ValueError):
        raise NotFound("There is no such order.")


def open_job(order: PrintOrder) -> PrintJob | None:
    return order.printer_jobs.filter(status__in=OPEN_JOB_STATUSES).select_related("partner").first()


def current_job(order: PrintOrder) -> PrintJob | None:
    """The printer that has it, or had it last (dispatched); never one that declined or was taken off it."""
    return (
        order.printer_jobs.exclude(status__in=(PrinterJobStatus.DECLINED, PrinterJobStatus.WITHDRAWN))
        .select_related("partner").first()
    )


# -- SkulGen staff --------------------------------------------------------------------------------------------


def assign(staff_user, order_id, partner_id, due_on: date, packing_note: str = "") -> PrintJob:
    access.require_staff(staff_user)
    if not isinstance(due_on, date):
        raise Rejected("Choose the day it must go out by.")
    if due_on < timezone.localdate():
        raise Rejected("The day it must go out by cannot be in the past.")
    with transaction.atomic():
        order = locked_order(order_id)
        if order.state != State.CONFIRMED:
            raise Rejected("Only a confirmed order is given to a printer.")
        if open_job(order) is not None:
            raise Rejected("This order is already with a printer.")
        partner = PrintPartner.objects.filter(id=partner_id, is_active=True).first()
        if partner is None:
            raise Rejected("Choose an active printer.")
        job = PrintJob.objects.create(order=order, partner=partner, due_on=due_on, assigned_by=staff_user,
                                      packing_note=str(packing_note or "").strip()[:2000])
        states.move(order, State.ASSIGNED, by=states.STAFF, action="assigned", staff_user=staff_user,
                    detail={"job": str(job.id), "dueOn": due_on.isoformat()})
        transaction.on_commit(lambda: _tell_printer(job.id))
    return job


def withdraw(staff_user, job_id, reason: str) -> PrintJob:
    """Take a job back before printing starts (to give it to another printer, say)."""
    access.require_staff(staff_user)
    reason = _text(reason, MAX_REASON)
    if not reason:
        raise Rejected("Say why the job is taken back.")
    with transaction.atomic():
        job = _job(job_id)
        order = locked_order(job.order_id)
        job = PrintJob.objects.select_for_update().get(id=job.id)
        if job.status not in (PrinterJobStatus.OFFERED, PrinterJobStatus.ACCEPTED) or order.state != State.ASSIGNED:
            raise Rejected("Only a job not yet being printed can be taken back. Put the order on hold instead.")
        job.status, job.closed_reason = PrinterJobStatus.WITHDRAWN, reason
        job.save(update_fields=["status", "closed_reason"])
        states.move(order, State.CONFIRMED, by=states.STAFF, action="printer_withdrawn", staff_user=staff_user,
                    reason=reason, detail={"job": str(job.id)})
    return job


def _job(job_id) -> PrintJob:
    try:
        return PrintJob.objects.get(id=job_id)
    except (PrintJob.DoesNotExist, ValueError):
        raise NotFound("There is no such job.")


# -- the printer (or SkulGen for them) ------------------------------------------------------------------------


def _locked_job(user, job_id, *, staff: bool) -> tuple[PrintOrder, PrintJob]:
    """The job and its order, locked (the order first, as everywhere). A printer reaches only their own jobs: any
    other is "no such job", the same as one that does not exist."""
    if staff:
        access.require_staff(user)
        job = _job(job_id)
    else:
        mine = partners.partners_for(user)
        job = PrintJob.objects.filter(id=job_id, partner__in=mine).first() if mine else None
        if job is None:
            raise NotFound("There is no such job.")
    order = locked_order(job.order_id)
    return order, PrintJob.objects.select_for_update().get(id=job.id)


def _by(staff: bool, user) -> dict:
    return {"by": states.STAFF, "staff_user": user} if staff else {"by": states.PRINTER, "printer_user": user}


def _paused(order: PrintOrder) -> None:
    if order.state == State.ON_HOLD:
        raise Rejected("SkulGen has paused this job. Wait until SkulGen tells you to go on.")
    if order.state == State.CANCELLED:
        raise Rejected("This order was cancelled. Do not print it.")


def accept(user, job_id, *, staff: bool = False) -> PrintJob:
    with transaction.atomic():
        order, job = _locked_job(user, job_id, staff=staff)
        _paused(order)
        if job.status != PrinterJobStatus.OFFERED:
            raise Rejected("Only a job waiting for an answer can be accepted.")
        job.status, job.accepted_at = PrinterJobStatus.ACCEPTED, timezone.now()
        job.save(update_fields=["status", "accepted_at"])
        by = _by(staff, user)
        states.record(order, "printer_accepted", staff_user=by.get("staff_user"), printer_user=by.get("printer_user"),
                      detail={"job": str(job.id)})
    return job


def decline(user, job_id, reason: str, *, staff: bool = False) -> PrintJob:
    reason = _text(reason, MAX_REASON)
    if not reason:
        raise Rejected("Say why you cannot take this job.")
    with transaction.atomic():
        order, job = _locked_job(user, job_id, staff=staff)
        if job.status not in (PrinterJobStatus.OFFERED, PrinterJobStatus.ACCEPTED) or order.state != State.ASSIGNED:
            raise Rejected("Once printing has started, the job cannot be declined. Call SkulGen.")
        job.status, job.closed_reason = PrinterJobStatus.DECLINED, reason
        job.save(update_fields=["status", "closed_reason"])
        states.move(order, State.CONFIRMED, action="printer_declined", reason=reason, detail={"job": str(job.id)},
                    **_by(staff, user))
    return job


def start(user, job_id, *, staff: bool = False) -> PrintJob:
    with transaction.atomic():
        order, job = _locked_job(user, job_id, staff=staff)
        _paused(order)
        if job.status != PrinterJobStatus.ACCEPTED:
            raise Rejected("Accept the job before starting it.")
        job.status, job.started_at = PrinterJobStatus.IN_PRODUCTION, timezone.now()
        job.save(update_fields=["status", "started_at"])
        states.move(order, State.IN_PRODUCTION, action="printing_started", detail={"job": str(job.id)},
                    **_by(staff, user))
    return job


def _photo(order: PrintOrder, job: PrintJob, data: bytes | None, mime_type: str):
    if not data:
        return None
    if mime_type not in PHOTO_TYPES:
        raise Rejected("Send the photo as a JPEG or PNG picture.")
    if len(data) > PHOTO_MAX_BYTES:
        raise Rejected(f"The photo is too big. Send one under {PHOTO_MAX_BYTES // (1024 * 1024)} MB.")
    try:
        check_signature(declared_mime_type=mime_type, head=data[:64])
        return store_generated(order.school, owner_type=QUALITY_PHOTO_OWNER, owner_id=str(job.id),
                               category=QUALITY_PHOTO_CATEGORY, file_name=f"quality-check{PHOTO_TYPES[mime_type]}",
                               data=data, mime_type=mime_type)
    except UploadRefused as error:
        raise Rejected(error.message)
    except MediaError as error:
        raise Rejected(error.message)


def quality_checked(user, job_id, *, photo: bytes | None, photo_type: str = "", note: str = "",
                    staff: bool = False) -> PrintJob:
    """The cards (or sheets) are printed and checked. The printer sends a photo of them; SkulGen staff doing it for a printer
    may leave it out."""
    note = _text(note, MAX_REASON)
    if not staff and not photo:
        raise Rejected("Add a photo of the printed work.")
    with transaction.atomic():
        order, job = _locked_job(user, job_id, staff=staff)
        _paused(order)
        if job.status != PrinterJobStatus.IN_PRODUCTION:
            raise Rejected("Start printing before the quality check.")
        asset = _photo(order, job, photo, photo_type)
        job.status, job.checked_at, job.quality_note = PrinterJobStatus.CHECKED, timezone.now(), note
        if asset is not None:
            job.quality_photo = asset
        job.save(update_fields=["status", "checked_at", "quality_note", "quality_photo"])
        states.move(order, State.QUALITY_CHECK, action="quality_checked", reason=note,
                    detail={"job": str(job.id), "photo": asset is not None}, **_by(staff, user))
    return job


def may_go_out(order: PrintOrder) -> bool:
    """Whether the order may be sent out now. The printer is told only yes or no, never about money."""
    return states.balance_settled(order) and order.state == State.QUALITY_CHECK


def dispatched(user, job_id, *, carrier: str = "", tracking: str = "", note: str = "", staff: bool = False) -> PrintJob:
    carrier, tracking, note = _text(carrier, 120), _text(tracking, 120), _text(note, MAX_REASON)
    with transaction.atomic():
        order, job = _locked_job(user, job_id, staff=staff)
        _paused(order)
        if job.status != PrinterJobStatus.CHECKED:
            raise Rejected("Do the quality check before sending it out.")
        if not states.balance_settled(order):
            raise Rejected("SkulGen has not cleared this job to go out yet. Keep it packed: SkulGen will tell you.")
        job.status, job.dispatched_at = PrinterJobStatus.DISPATCHED, timezone.now()
        job.carrier, job.tracking, job.dispatch_note = carrier, tracking, note
        job.save(update_fields=["status", "dispatched_at", "carrier", "tracking", "dispatch_note"])
        states.move(order, State.DISPATCHED, action="dispatched", reason=note,
                    detail={"job": str(job.id), "carrier": carrier, "tracking": tracking}, **_by(staff, user))
        transaction.on_commit(lambda: _tell_school(order.id))
    return job


# -- the files ------------------------------------------------------------------------------------------------


def job_files(job: PrintJob) -> list[PrintFile]:
    return list(PrintFile.objects.filter(order_id=job.order_id, round=job.order.files_round))


def files_open(job: PrintJob) -> bool:
    return job.status in FILE_JOB_STATUSES and job.order.state in _FILES_OPEN_WHILE


def file_link(user, job: PrintJob, file: PrintFile) -> str:
    """A token for one file, for this login and this job, that works for FILE_LINK_SECONDS."""
    return signing.dumps({"j": str(job.id), "f": str(file.id), "u": str(user.pk)}, salt=_SALT, compress=True)


def open_file(user, token: str, *, ip: str | None = None) -> tuple[PrintFile, bytes]:
    """The file a link names, if it has not expired, is this login's, and its job is still being worked on.
    Recorded every time."""
    try:
        found = signing.loads(token, salt=_SALT, max_age=FILE_LINK_SECONDS)
    except signing.SignatureExpired:
        raise Rejected("This link has expired. Open the job again for a new one.")
    except signing.BadSignature:
        raise NotFound("There is no such file.")
    if not isinstance(found, dict) or found.get("u") != str(user.pk):
        raise NotFound("There is no such file.")
    mine = partners.partners_for(user)
    job = PrintJob.objects.select_related("order").filter(id=found.get("j"), partner__in=mine).first() if mine else None
    file = PrintFile.objects.select_related("asset").filter(id=found.get("f")).first()
    if job is None or file is None or file.order_id != job.order_id or file.round != job.order.files_round:
        raise NotFound("There is no such file.")
    if not files_open(job):
        raise Rejected("This job's files are closed.")
    data = get_storage().read_bytes(file.asset.storage_key, max_bytes=_MAX_FILE_BYTES)
    PrintFileDownload.objects.create(file=file, job=job, user=user, ip=ip)
    return file, data


def staff_open_file(staff_user, file_id, *, ip: str | None = None) -> tuple[PrintFile, bytes]:
    access.require_staff(staff_user)
    file = PrintFile.objects.select_related("asset", "order").filter(id=file_id).first()
    if file is None:
        raise NotFound("There is no such file.")
    data = get_storage().read_bytes(file.asset.storage_key, max_bytes=_MAX_FILE_BYTES)
    PrintFileDownload.objects.create(file=file, job=None, user=staff_user, ip=ip)
    return file, data


def file_name(order: PrintOrder, file: PrintFile) -> str:
    part = f" part {file.part} of {file.parts}" if file.parts > 1 else ""
    name = "".join(c if c.isalnum() or c in " ._-" else " " for c in f"{order.reference} {file.class_name}{part}")
    return " ".join(name.split())[:120] or "print-file"


# -- the board ------------------------------------------------------------------------------------------------


def flags(order: PrintOrder, job: PrintJob | None, today: date | None = None) -> list[str]:
    """What needs SkulGen's eye on this order (the console board)."""
    today = today or timezone.localdate()
    found = []
    if order.state == State.DISPUTED:
        found.append("problem")
    if order.payments.filter(status=PaymentStatus.AWAITING_CHECK).exists():
        found.append("transfer")
    if order.state == State.CONFIRMED and job is None and (
        timezone.now() - (order.updated_at or order.created_at) > timedelta(days=UNASSIGNED_DAYS)
    ):
        found.append("needs_printer")
    if job is not None and job.status in OPEN_JOB_STATUSES:
        if today > job.due_on:
            found.append("late")
        elif (job.due_on - today).days <= AT_RISK_DAYS:
            found.append("at_risk")
        if job.status == PrinterJobStatus.OFFERED and timezone.now() - job.assigned_at > timedelta(days=1):
            found.append("unanswered")
    if order.state == State.QUALITY_CHECK and not states.balance_settled(order):
        found.append("balance_holds_it")
    if order.state not in (State.DELIVERED, State.CLOSED, State.CANCELLED) and order.approved_at is not None:
        from . import timing  # here, not at the top: timing reads the printers' models, as this module does

        if timing.after_deadline(order, today):
            found.append("after_deadline")
    if order.reprint_of_id is not None and order.state not in (State.CANCELLED, State.CLOSED):
        from . import reprints  # here, not at the top: reprints reads the checks, which read the files

        if reprints.is_free(order):
            found.append("free_reprint")
    return found


def work_in_hand(partner: PrintPartner) -> int:
    """Copies (cards, booklets or sheets) in this printer's open jobs."""
    return PrintJob.objects.filter(partner=partner, status__in=OPEN_JOB_STATUSES).aggregate(
        total=Sum("order__quantity"))["total"] or 0


# -- telling people -------------------------------------------------------------------------------------------


def _tell_printer(job_id) -> None:
    """Email the printer's logins that a job is waiting. Never a pupil's name, a price or the school's contacts."""
    job = PrintJob.objects.select_related("order__product", "partner").filter(id=job_id).first()
    if job is None:
        return
    emails = list(job.partner.users.filter(is_active=True, user__is_active=True).values_list("user__email", flat=True))
    emails = [e for e in {*(emails or []), job.partner.email} if e]
    if not emails:
        return
    order = job.order
    lines = [
        f"SkulGen has a new print job for {job.partner.name}:",
        "",
        f"  Job: {order.reference}",
        f"  {order.product.name}: {order.quantity}",
        f"  To go out by: {job.due_on:%A %d %B %Y}",
        "",
        f"Open the printer portal to accept or decline it: {settings.PRINTER_PORTAL_URL}",
    ]
    try:
        EmailMultiAlternatives(f"New SkulGen Print job {order.reference}", "\n".join(lines) + "\n",
                               settings.DEFAULT_FROM_EMAIL, emails).send()
    except Exception:  # noqa: BLE001 - the job is given either way; the portal shows it
        logger.warning("could not email the printer about job %s", job_id, exc_info=True)


def _tell_school(order_id) -> None:
    """Tell the people following the order that it is on its way (no pupil's name in it)."""
    from apps.notifications.services import notify_many
    from apps.schools.models import Membership, Role

    order = PrintOrder.objects.select_related("product").filter(id=order_id).first()
    if order is None:
        return
    ids = {order.created_by_id, order.approved_by_id}
    people = Membership.objects.filter(school_id=order.school_id, is_active=True).filter(
        id__in=[i for i in ids if i]) | Membership.objects.filter(school_id=order.school_id, is_active=True,
                                                                  role=Role.PROPRIETOR)
    try:
        notify_many(people.distinct(), "print_order_dispatched", "Your print order is on its way",
                    f"{order.reference} ({order.product.name}) was sent out.", {"orderId": str(order.id)})
    except Exception:  # noqa: BLE001 - the order moved either way; the app shows it
        logger.warning("could not tell the school about order %s", order_id, exc_info=True)
