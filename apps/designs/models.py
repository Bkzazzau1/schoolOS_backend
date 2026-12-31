import uuid

from django.db import models
from django.utils import timezone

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
