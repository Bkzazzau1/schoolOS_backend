"""Partner printers, the jobs SkulGen gives them, and what comes back (print.md 8, 9, 11; step 8).

A partner printer is not a school member and is never SkulGen staff (`is_staff` would open the whole console). They
sign in to their own portal (`/printer/`) through a `PrintPartnerUser` link, and see only the jobs given to them: never
a school's price, SkulGen's margin or a list of pupils. Imported by models.py, so Django finds these models there.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .constants import DisputeKind, DisputeOutcome, DisputeStatus, OPEN_JOB_STATUSES, PrinterJobStatus


class PrintPartner(models.Model):
    """A printing business SkulGen sends work to."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    #: Where they are (a town and state), to choose a printer near a school.
    area = models.CharField(max_length=120, blank=True)
    address = models.TextField(blank=True)
    #: About how many cards they can print in a day (0: not known). The board shows the work in hand against it.
    daily_capacity = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    #: Exam papers (phase 2) go only to printers approved for them.
    approved_for_exams = models.BooleanField(default=False)
    #: SkulGen's own note, never shown to the printer.
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PrintPartnerUser(models.Model):
    """Someone who signs in to the printer portal for a printer. Their login belongs to no school."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    partner = models.ForeignKey(PrintPartner, on_delete=models.CASCADE, related_name="users")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="print_partner_links")
    is_active = models.BooleanField(default=True)
    added_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["partner", "user"], name="print_partner_user_once")]

    def __str__(self):
        return f"{self.user} for {self.partner}"


class PrintJob(models.Model):
    """One order given to one printer. When a printer declines, or SkulGen takes it back, the order gets a new job
    and this one stays as it was, so who had it and why is never lost."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey("printing.PrintOrder", on_delete=models.PROTECT, related_name="printer_jobs")
    partner = models.ForeignKey(PrintPartner, on_delete=models.PROTECT, related_name="jobs")
    status = models.CharField(max_length=16, choices=PrinterJobStatus.choices, default=PrinterJobStatus.OFFERED)
    #: The day it must be dispatched by.
    due_on = models.DateField()
    #: SkulGen's instructions to the printer: packing, labelling, who to hand it to.
    packing_note = models.TextField(blank=True)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    assigned_at = models.DateTimeField(default=timezone.now)
    accepted_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    closed_reason = models.CharField(max_length=300, blank=True)
    #: The photo taken at the quality check (private media, category print_quality_photo).
    quality_photo = models.ForeignKey("schoolos_media.MediaAsset", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+")
    quality_note = models.CharField(max_length=300, blank=True)
    carrier = models.CharField(max_length=120, blank=True)
    tracking = models.CharField(max_length=120, blank=True)
    dispatch_note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=Q(status__in=OPEN_JOB_STATUSES),
                                    name="print_job_one_open_per_order"),
        ]
        indexes = [models.Index(fields=["partner", "status"], name="print_job_partner_status")]

    def __str__(self):
        return f"{self.order_id} with {self.partner_id}: {self.status}"


class PrintFileDownload(models.Model):
    """Every time a printer (or SkulGen staff) opens one of an order's files. Never changed or deleted."""

    id = models.BigAutoField(primary_key=True)
    file = models.ForeignKey("printing.PrintFile", on_delete=models.PROTECT, related_name="downloads")
    #: The printer's job it was opened for; empty when SkulGen staff opened it in the console.
    job = models.ForeignKey(PrintJob, null=True, blank=True, on_delete=models.PROTECT, related_name="downloads")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-at"]

    def save(self, *args, **kwargs):
        if self.pk is not None and PrintFileDownload.objects.filter(pk=self.pk).exists():
            raise ValueError("A download record is never changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("A download record is never deleted.")


class PrintDispute(models.Model):
    """A problem the school reported with what it received. SkulGen staff resolve it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey("printing.PrintOrder", on_delete=models.PROTECT, related_name="disputes")
    kind = models.CharField(max_length=12, choices=DisputeKind.choices)
    description = models.TextField()
    #: A photo of what was wrong, if the school sent one. Only SkulGen staff open it (never the printer).
    photo = models.ForeignKey("schoolos_media.MediaAsset", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    raised_by = models.ForeignKey("schools.Membership", on_delete=models.PROTECT, related_name="+")
    raised_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=DisputeStatus.choices, default=DisputeStatus.OPEN)
    outcome = models.CharField(max_length=12, choices=DisputeOutcome.choices, blank=True)
    #: What SkulGen tells the school it did about it.
    resolution = models.TextField(blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-raised_at"]
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=Q(status=DisputeStatus.OPEN),
                                    name="print_dispute_one_open_per_order"),
        ]
