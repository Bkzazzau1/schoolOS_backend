"""Fingerprint readers a school plugs into a phone, tablet or Windows computer, and the
fingerprints registered with them.

A reader is an add-on, like the wall terminals: the school orders it from SkulGen and
SkulGen sets how many readers the school may use. The first time a reader is
connected it takes one of those places.

A fingerprint is kept only as the reader's own template (a few hundred bytes of
feature points, not a picture of the finger). It is sealed before it reaches the
database and opened only to be sent to a phone, tablet or computer with one of the
school's readers attached, which needs it to recognise the finger without the internet. It
never travels with the ordinary sync records, so no other phone ever holds it.

Every registration records who agreed to it - the pupil's parent or guardian, or the
member of staff - and who registered it. A parent can remove their own child's
fingerprints in the app, and a member of staff their own; the school's owner and
administrator can remove anybody's. Removing deletes the templates, not just hides them.
"""

import uuid

from django.db import models

from apps.schools.models import Membership, School
from apps.students.models import Student


class FingerprintSetup(models.Model):
    """How many readers SkulGen has activated for this school."""

    school = models.OneToOneField(School, on_delete=models.CASCADE, related_name="fingerprint_setup")
    readers_allowed = models.PositiveSmallIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.school} · {self.readers_allowed} readers"


class PersonKind(models.TextChoices):
    STUDENT = "student", "Pupil"
    STAFF = "staff", "Member of staff"


class FingerprintPerson(models.Model):
    """One person whose fingerprints are registered, and the agreement to it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="fingerprint_people")
    kind = models.CharField(max_length=16, choices=PersonKind.choices)
    student = models.OneToOneField(Student, null=True, blank=True, on_delete=models.CASCADE, related_name="fingerprints")
    membership = models.OneToOneField(
        Membership, null=True, blank=True, on_delete=models.CASCADE, related_name="fingerprints"
    )
    #: Who agreed: the parent or guardian by name, or the member of staff themselves.
    consent_from = models.CharField(max_length=120)
    consent_recorded_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    consent_recorded_by_name = models.CharField(max_length=200)
    consent_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(kind="student", student__isnull=False, membership__isnull=True))
                | (models.Q(kind="staff", membership__isnull=False, student__isnull=True)),
                name="fingerprint_person_one_kind",
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.student_id or self.membership_id}"


class FingerprintTemplate(models.Model):
    """One finger of one person, as the reader's template, sealed."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    person = models.ForeignKey(FingerprintPerson, on_delete=models.CASCADE, related_name="templates")
    #: 0 right thumb ... 4 right little finger, 5 left thumb ... 9 left little finger.
    finger = models.PositiveSmallIntegerField()
    sealed = models.BinaryField()
    #: The kind of reader that made it ("usb", "bluetooth" or "pc"): the bytes are the reader's own format.
    reader_kind = models.CharField(max_length=16)
    enrolled_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    enrolled_by_name = models.CharField(max_length=200)
    enrolled_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["person", "finger"], name="fingerprint_once_per_finger")]

    def __str__(self):
        return f"{self.person} finger {self.finger}"
