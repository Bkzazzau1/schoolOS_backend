"""Attendance terminals at the school gate, and what they send.

A terminal is the fingerprint, card or face machine a school screws to the
wall. It knows nothing about SkulGen accounts: it knows a number per person
and the moment that person was recognised. Everything it sends is kept here
exactly as it came, so a number nobody has been matched to yet is not lost -
it is matched later, when the school says whose it is.
"""

from django.db import models

from apps.schools.models import Membership, School


class Terminal(models.Model):
    """One machine, known by the serial number printed on it. A serial belongs
    to one school at a time; the school's own list of terminals is the synced
    record the app edits, and this row is how a message from the machine finds
    its school quickly."""

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="gate_terminals")
    serial = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=64, blank=True)
    #: The last time the machine spoke to this server at all.
    last_seen_at = models.DateTimeField(null=True, blank=True)
    #: The last time that was written where the app can read it (kept coarse on purpose).
    told_at = models.DateTimeField(null=True, blank=True)
    last_punch_at = models.DateTimeField(null=True, blank=True)
    #: The machine's own bookmark for what it has already sent.
    attlog_stamp = models.CharField(max_length=32, blank=True)
    #: The machine sent a punch dated in the future: its clock needs correcting.
    clock_ahead = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.serial} · {self.school}"


class Punch(models.Model):
    """One recognition at a terminal: this number, at this moment."""

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="punches")
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    number = models.CharField(max_length=24)
    at = models.DateTimeField()
    #: How the machine recognised the person (its own code: 1 fingerprint, 15 face...).
    verify = models.PositiveSmallIntegerField(default=0)
    status = models.PositiveSmallIntegerField(default=0)
    received_at = models.DateTimeField()
    #: Whose number it was when it was matched. Empty until the school says.
    membership = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [
            # A machine sends the same punch again after a lost answer; it is one punch.
            models.UniqueConstraint(fields=["terminal", "number", "at"], name="unique_terminal_punch")
        ]
        indexes = [
            models.Index(fields=["school", "membership", "at"]),
            models.Index(fields=["school", "at"]),
        ]

    def __str__(self):
        return f"{self.number} @ {self.at:%Y-%m-%d %H:%M:%S}"
