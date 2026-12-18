"""A proprietors' union running its own affairs: who its members are, when
it meets, and what it tells them.

The union itself is apps.transferverify's SchoolProprietorAssociation - one
row per chapter, at any depth (a state chapter, the local government chapters
under it, and anything under those). Nothing here is about a school's pupils
or a family's fees: a member is a proprietor, a person, and many of them run
schools that are not on SkulGen at all.
"""

import uuid

from django.conf import settings
from django.db import models

from apps.transferverify.models import SchoolProprietorAssociation


class MemberStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    LEFT = "left", "Left"


class UnionMember(models.Model):
    """One proprietor on one chapter's register."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    association = models.ForeignKey(SchoolProprietorAssociation, on_delete=models.CASCADE, related_name="members")
    #: The chapter's own running number, never reused: 1, 2, 3...
    number = models.PositiveIntegerField()
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    school_name = models.CharField(max_length=200, blank=True)
    #: Their office in the chapter, in the union's own words: Chairman, Secretary, Member...
    position = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=12, choices=MemberStatus.choices, default=MemberStatus.ACTIVE)
    joined_on = models.DateField()
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["association", "number"], name="one_member_number_per_chapter"),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.association})"


class ApplicationStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    APPROVED = "approved", "Approved"
    DECLINED = "declined", "Declined"


class UnionApplication(models.Model):
    """A proprietor asking to join a chapter through its public form. Not a
    member, and holding no member number, until the chapter's administrator
    approves it - anybody at all can fill the form in."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    association = models.ForeignKey(SchoolProprietorAssociation, on_delete=models.CASCADE, related_name="applications")
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40)
    email = models.EmailField(blank=True)
    school_name = models.CharField(max_length=200)
    note = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=ApplicationStatus.choices, default=ApplicationStatus.PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    #: The line on the register this became, once approved.
    member = models.ForeignKey(UnionMember, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["submitted_at"]

    def __str__(self):
        return f"{self.full_name} -> {self.association}"


class MeetingStatus(models.TextChoices):
    SCHEDULED = "scheduled", "Scheduled"
    HELD = "held", "Held"
    CANCELLED = "cancelled", "Cancelled"


class UnionMeeting(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    association = models.ForeignKey(SchoolProprietorAssociation, on_delete=models.CASCADE, related_name="meetings")
    title = models.CharField(max_length=200)
    starts_at = models.DateTimeField()
    venue = models.CharField(max_length=250, blank=True)
    agenda = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=MeetingStatus.choices, default=MeetingStatus.SCHEDULED)
    #: What was decided, written up after the meeting.
    minutes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-starts_at"]

    def __str__(self):
        return f"{self.title} ({self.starts_at:%Y-%m-%d})"


class UnionNotice(models.Model):
    """One notice on a chapter's board. Posting is the record; emailing it is
    a separate fact, written down honestly - how many addresses it actually
    went to, or why it went to none."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    association = models.ForeignKey(SchoolProprietorAssociation, on_delete=models.CASCADE, related_name="notices")
    title = models.CharField(max_length=200)
    body = models.TextField()
    #: Also for the members of every chapter under this one.
    include_sub_chapters = models.BooleanField(default=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    posted_at = models.DateTimeField(auto_now_add=True)
    emailed_to = models.PositiveIntegerField(default=0)
    #: Empty when the email went out; otherwise the plain reason it did not.
    email_problem = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ["-posted_at"]

    def __str__(self):
        return self.title
