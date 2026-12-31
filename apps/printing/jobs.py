"""Durable background work for orders: making their files (files.py). The same claim, lease and backoff as
apps/media/jobs.py. A job row is written in the same transaction as the decision that needs it (services.submit);
the work itself runs outside any transaction, from `manage.py run_print_jobs --loop`.
"""

import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from . import files
from .constants import BACKOFF_SECONDS, LEASE_SECONDS, MAX_ATTEMPTS, JobStatus
from .models import PrintFileJob, PrintOrder

logger = logging.getLogger(__name__)


def enqueue(order: PrintOrder) -> PrintFileJob:
    job, _ = PrintFileJob.objects.get_or_create(
        idempotency_key=f"{order.id}:{order.files_round}",
        defaults={"school": order.school, "order": order, "round": order.files_round, "run_after": timezone.now()},
    )
    return job


def _lease(now):
    return now + timedelta(seconds=LEASE_SECONDS)


def _claim(now) -> PrintFileJob | None:
    due = PrintFileJob.objects.filter(
        Q(status__in=(JobStatus.QUEUED, JobStatus.RETRY), run_after__lte=now)
        | Q(status=JobStatus.RUNNING, lease_until__lt=now)
    ).order_by("run_after", "created_at")
    for candidate in due[:10]:
        claimed = PrintFileJob.objects.filter(
            pk=candidate.pk, status=candidate.status, updated_at=candidate.updated_at
        ).update(status=JobStatus.RUNNING, lease_until=_lease(now), attempts=candidate.attempts + 1,
                 updated_at=timezone.now())
        if claimed:
            return PrintFileJob.objects.get(pk=candidate.pk)
    return None


def _finish(job: PrintFileJob, status: str, *, code: str = "", run_after=None) -> None:
    job.status, job.last_error_code = status, code
    if run_after is not None:
        job.run_after = run_after
    if status in (JobStatus.SUCCEEDED, JobStatus.FAILED):
        job.finished_at, job.lease_until = timezone.now(), None
    job.save(update_fields=["status", "last_error_code", "run_after", "finished_at", "lease_until", "updated_at"])


def run_next(now=None) -> PrintFileJob | None:
    job = _claim(now or timezone.now())
    if job is None:
        return None

    def keep_alive():
        PrintFileJob.objects.filter(pk=job.pk, status=JobStatus.RUNNING).update(lease_until=_lease(timezone.now()))

    try:
        files.make(job, keep_alive=keep_alive)
    except Exception as error:  # noqa: BLE001 - a job must never stop the worker; it is tried again or given up
        logger.exception("print files for order %s failed", job.order_id)
        code = (getattr(error, "code", "") or type(error).__name__ or "unexpected_error")[:40]
        index = min(job.attempts, len(BACKOFF_SECONDS)) - 1
        if job.attempts < MAX_ATTEMPTS:
            _finish(job, JobStatus.RETRY, code=code, run_after=timezone.now() + timedelta(seconds=BACKOFF_SECONDS[index]))
        else:
            _finish(job, JobStatus.FAILED, code=code)
            files.give_up(job)
    else:
        _finish(job, JobStatus.SUCCEEDED)
    return PrintFileJob.objects.get(pk=job.pk)


def drain(*, limit: int | None = None) -> int:
    done = 0
    while limit is None or done < limit:
        if run_next() is None:
            break
        done += 1
    return done
