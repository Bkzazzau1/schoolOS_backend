import uuid

from django.db import models
from django.utils import timezone

from apps.media.models import MediaAsset
from apps.schools.models import Membership, School


class SchoolDesignVersion(models.Model):
    """One published version of a school's design. Never changed or deleted once made: a print order keeps the version
    it was approved with, and an issued document names the version it was drawn from.

    The draft the owner published from is a synced `school_design` record (handlers.DesignHandler); this keeps a frozen
    copy of its design document, and the newest version of each design is also synced to every device as a
    `school_design_published` record.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="+")
    #: The draft's entity id: "report_card", or "report_card:primary" for a section's own design.
    design_id = models.CharField(max_length=140)
    product = models.CharField(max_length=32)
    #: The section this design is for; empty for the whole school.
    section = models.CharField(max_length=128, blank=True)
    #: 1 for the first version of this design, then 2, 3, ...
    number = models.PositiveIntegerField()
    #: The complete design document (format.normalize), exactly as published.
    design = models.JSONField()
    checksum = models.CharField(max_length=64)
    published_by = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    published_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["school", "design_id", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["school", "design_id", "number"], name="designs_one_number_per_version"),
        ]
        indexes = [models.Index(fields=["school", "design_id", "-number"], name="designs_version_newest")]

    def __str__(self):
        return f"{self.design_id} v{self.number}"


class IssuedDocument(models.Model):
    """A copy of a document the server made and froze: its exact contents, the design and look it was drawn with,
    and the PDF itself. Nothing later changes what it says. Its random token is what the document's QR code opens
    (web.verify), which tells anyone holding the paper whether it is still the school's current copy.

    The same report card, at the same version, with the same design and look, is issued once: printing it again
    gives back the same file. When the card is reopened for correction, every copy of it becomes `replaced` at once;
    when a newer version of the card is issued, the copies of its earlier versions do too.

    A student ID card (kind "id_card", id_cards.py) is a copy of what a pupil's card shows: its subject is the pupil,
    and each new card of theirs has the next number as its version. No PDF is kept: cards are drawn many to a page.
    A plastic card ordered from SkulGen Print is `pending` until the order is delivered, and only then valid.
    """

    class Status(models.TextChoices):
        VALID = "valid", "Valid"
        REPLACED = "replaced", "Replaced by a newer copy"
        CANCELLED = "cancelled", "Cancelled"
        PENDING = "pending", "Not valid until it is delivered"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="+")
    #: What it is: "report_card" or "id_card".
    kind = models.CharField(max_length=32)
    #: The id of what it is a copy of (the report card's id, the pupil's id) and that record's own version when it
    #: was issued (a report card's version, the number of a pupil's card).
    subject_id = models.CharField(max_length=128)
    subject_version = models.PositiveIntegerField()
    #: The published design version it was drawn with; None when the school had none (the template's own design).
    design_version = models.ForeignKey(SchoolDesignVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    design = models.JSONField()
    #: The contents exactly as printed (never a passport photograph: that stays in the media service).
    data = models.JSONField()
    #: Changes when the design or the school's look (logo, brand kit, signatures) does.
    fingerprint = models.CharField(max_length=64)
    #: Random, at least 128 bits, and never anything about the pupil or the card.
    token = models.CharField(max_length=64, unique=True)
    #: What the QR check shows, and nothing more: the pupil's initials, the session and the term.
    initials = models.CharField(max_length=24)
    session = models.CharField(max_length=120)
    term = models.CharField(max_length=80)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.VALID)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    #: The frozen PDF: a private media file (category issued_document), set once it is made.
    pdf = models.ForeignKey(MediaAsset, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    pdf_sha256 = models.CharField(max_length=64, blank=True)
    issued_for = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    issued_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["school", "kind", "subject_id", "-subject_version", "-issued_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "kind", "subject_id", "subject_version", "fingerprint"], name="designs_issue_once"
            ),
        ]
        indexes = [models.Index(fields=["school", "kind", "subject_id"], name="designs_issued_subject")]

    def __str__(self):
        return f"{self.kind} {self.subject_id} v{self.subject_version}"


class SerialCounter(models.Model):
    """The last answer booklet number a school used. Numbers only ever go up, so no two booklets of a school share
    one, whoever prints them and however many times a class set is made again."""

    school = models.OneToOneField(School, on_delete=models.PROTECT, primary_key=True, related_name="+")
    last = models.PositiveBigIntegerField(default=0)

    def __str__(self):
        return f"{self.school_id}: {self.last}"


class SerialBatch(models.Model):
    """A run of booklet numbers given out at once: for a download of named booklets, or for a SkulGen Print order.
    Kept so a number found on a booklet says when it was made and for which class. A number never holds anything
    about the pupil (never an admission number)."""

    class Purpose(models.TextChoices):
        DOWNLOAD = "download", "Downloaded"
        ORDER = "order", "SkulGen Print order"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name="+")
    product = models.CharField(max_length=32)
    first = models.PositiveBigIntegerField()
    last = models.PositiveBigIntegerField()
    count = models.PositiveIntegerField()
    purpose = models.CharField(max_length=12, choices=Purpose.choices)
    #: The order it was for, when it was for one.
    reference = models.CharField(max_length=80, blank=True)
    class_id = models.CharField(max_length=64, blank=True)
    term_id = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["school", "-first"]
        indexes = [models.Index(fields=["school", "first"], name="designs_serial_first")]

    def __str__(self):
        return f"{self.product} {self.first}-{self.last}"
