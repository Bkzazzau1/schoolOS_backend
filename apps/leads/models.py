"""Leads: schools that are not on SkulGen yet, and where SkulGen's own staff are with each one.

A lead comes from the website's "Request a demo" form, from a union's register of proprietors (only with the union's agreement), or is
added by hand in the console. Each moves through a simple pipeline - new, contacted, demo booked, signed up, won or lost - with a
next follow-up date, the SkulGen person looking after it, and a timeline of what happened (calls, messages, notes, status changes).

When someone signs up for SkulGen with a lead's email address or phone number, the lead is marked signed up and linked to the new
school (see matching.py), so we can tell later where each customer came from.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class LeadSource(models.TextChoices):
    WEBSITE = "website", "Website demo request"
    UNION = "union", "Union register"
    MANUAL = "manual", "Added by SkulGen"


class LeadStatus(models.TextChoices):
    NEW = "new", "New"
    CONTACTED = "contacted", "Contacted"
    DEMO = "demo", "Demo booked"
    SIGNED_UP = "signed_up", "Signed up"
    WON = "won", "Won"
    LOST = "lost", "Lost"


#: Still being worked: not yet a customer and not given up on.
OPEN_STATUSES = (LeadStatus.NEW, LeadStatus.CONTACTED, LeadStatus.DEMO)


class ContactRole(models.TextChoices):
    PROPRIETOR = "proprietor", "Proprietor / owner"
    PRINCIPAL = "principal", "Principal / head teacher"
    ADMINISTRATOR = "administrator", "Administrator"
    BURSAR = "bursar", "Bursar / accountant"
    OTHER = "other", "Other"


class SchoolSize(models.TextChoices):
    UNDER_100 = "under_100", "Under 100 students"
    TO_300 = "100_300", "100 - 300 students"
    TO_700 = "300_700", "300 - 700 students"
    TO_1500 = "700_1500", "700 - 1,500 students"
    OVER_1500 = "over_1500", "Over 1,500 students"


class Lead(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school_name = models.CharField(max_length=200)
    contact_name = models.CharField(max_length=200, blank=True)
    contact_role = models.CharField(max_length=20, choices=ContactRole.choices, blank=True)
    #: As given, and as an 11-digit Nigerian number when it is one (for matching and for calling).
    phone = models.CharField(max_length=40, blank=True)
    phone_normalized = models.CharField(max_length=11, blank=True, db_index=True)
    email = models.EmailField(blank=True, db_index=True)
    #: One of apps.schools.places.STATES, or empty; the LGA as typed.
    state = models.CharField(max_length=20, blank=True)
    lga = models.CharField(max_length=100, blank=True)
    school_type = models.CharField(max_length=40, blank=True)
    size = models.CharField(max_length=20, choices=SchoolSize.choices, blank=True)
    #: What they wrote on the form, or what the person adding it knew.
    message = models.TextField(blank=True)
    #: The invite code the visitor came to skulgen.com with (?ref=CODE): when they start a school, it joins with that invite.
    referral_code = models.CharField(max_length=20, blank=True)

    source = models.CharField(max_length=10, choices=LeadSource.choices)
    union = models.ForeignKey("transferverify.SchoolProprietorAssociation", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    union_member = models.ForeignKey("unions.UnionMember", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    status = models.CharField(max_length=10, choices=LeadStatus.choices, default=LeadStatus.NEW)
    lost_reason = models.CharField(max_length=300, blank=True)
    #: The SkulGen staff member looking after it.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    next_follow_up = models.DateField(null=True, blank=True)
    #: The school they started on SkulGen, once they did.
    school = models.ForeignKey("schools.School", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    signed_up_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    #: The last time anything was recorded on its timeline.
    last_activity_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # A union member becomes a lead once, however often the register is imported.
            models.UniqueConstraint(fields=["union_member"], condition=Q(union_member__isnull=False), name="one_lead_per_union_member"),
            models.CheckConstraint(condition=~Q(status="lost") | ~Q(lost_reason=""), name="a_lost_lead_says_why"),
        ]
        indexes = [models.Index(fields=["status", "next_follow_up"]), models.Index(fields=["source", "created_at"])]

    def __str__(self):
        return self.school_name

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


class ActivityKind(models.TextChoices):
    NOTE = "note", "Note"
    CALL = "call", "Phone call"
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"
    MEETING = "meeting", "Meeting / demo"
    #: Written by SkulGen itself: created, status changed, assigned, signed up.
    SYSTEM = "system", "Update"


#: What a person can record by hand.
MANUAL_KINDS = [k for k in ActivityKind if k != ActivityKind.SYSTEM]


class LeadActivity(models.Model):
    """One thing on a lead's timeline. Never edited or deleted."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="activities")
    kind = models.CharField(max_length=10, choices=ActivityKind.choices)
    text = models.TextField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
