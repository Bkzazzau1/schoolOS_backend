"""Campaigns: messages SkulGen's own staff send to schools from the console
(apps.console.marketing_views) - never generated automatically, and never something
a school's own people can write.

One campaign can go out four ways at once:

* a pop-up in the app (shown to everyone it is for while it runs, including people
  who join a school after it was sent),
* the in-app inbox (apps.notifications - one message per person per school, made
  when it is sent),
* email, through the server's email provider (Brevo), and
* SMS, through Termii (apps.announcements.termii).

It reaches schools chosen by place, plan, type and union, or picked by hand, and
inside them the kinds of people ticked: owners, leadership, staff, parents and
students. Email and SMS go out from a queue (CampaignDelivery) worked through by
the send_campaigns command, so a large campaign never holds up the console.

This was PlatformAnnouncement, a pop-up only, before campaigns could do more; the
ones sent then are campaigns with only the pop-up ticked.
"""

import uuid

from django.conf import settings
from django.db import models


class AudienceGroup(models.TextChoices):
    OWNERS = "owners", "Owners"
    LEADERSHIP = "leadership", "Leadership (principal and administrator)"
    STAFF = "staff", "Staff"
    PARENTS = "parents", "Parents"
    STUDENTS = "students", "Students"


#: The school roles (apps.schools.models.Role) inside each group.
GROUP_ROLES = {
    AudienceGroup.OWNERS: ("proprietor",),
    AudienceGroup.LEADERSHIP: ("principal", "administrator"),
    AudienceGroup.STAFF: ("teacher", "accountant", "staff", "driver"),
    AudienceGroup.PARENTS: ("parent",),
    AudienceGroup.STUDENTS: ("student",),
}


class SchoolScope(models.TextChoices):
    ALL = "all", "Every school"
    FILTERED = "filtered", "Schools that match"
    CHOSEN = "chosen", "Schools picked by hand"


class CampaignStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    #: Sent from the console; waiting for its start time or for the sender.
    SCHEDULED = "scheduled", "Scheduled"
    #: Its emails and texts are going out.
    SENDING = "sending", "Sending"
    SENT = "sent", "Sent"


class Campaign(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=120)
    body = models.TextField()
    #: A picture shown above the message, kept in the database so it lives and is
    #: backed up with the campaign. PNG or JPEG, at most PICTURE_MAX_BYTES.
    picture = models.BinaryField(null=True, blank=True, editable=False)
    picture_type = models.CharField(max_length=20, blank=True)
    button_label = models.CharField(max_length=40, blank=True)
    button_url = models.URLField(max_length=500, blank=True)
    #: The text message, when SMS is ticked. Kept separate from the body: an SMS
    #: costs a page per 160 characters, so it is usually shorter.
    sms_text = models.CharField(max_length=480, blank=True)

    by_popup = models.BooleanField(default=True)
    by_inbox = models.BooleanField(default=False)
    by_email = models.BooleanField(default=False)
    by_sms = models.BooleanField(default=False)

    #: Marketing goes only to people who have not turned off SkulGen's news by
    #: email or SMS; a service notice (planned downtime, a price change) goes to
    #: everyone it is for.
    is_marketing = models.BooleanField(default=True)

    audience_groups = models.JSONField(default=list, blank=True)
    school_scope = models.CharField(max_length=10, choices=SchoolScope.choices, default=SchoolScope.ALL)
    #: For SchoolScope.FILTERED: a school must match every list that is not empty.
    states = models.JSONField(default=list, blank=True)
    lgas = models.JSONField(default=list, blank=True)
    plan_statuses = models.JSONField(default=list, blank=True)
    school_types = models.JSONField(default=list, blank=True)
    unions = models.ManyToManyField(
        "transferverify.SchoolProprietorAssociation", blank=True, related_name="+"
    )
    #: For SchoolScope.CHOSEN.
    schools = models.ManyToManyField("schools.School", blank=True, related_name="+")

    status = models.CharField(max_length=10, choices=CampaignStatus.choices, default=CampaignStatus.DRAFT)
    #: When it starts: the pop-up appears and sending begins. Empty on a draft
    #: means "as soon as it is sent".
    effective_from = models.DateTimeField(null=True, blank=True)
    #: When the pop-up stops showing. Ending a campaign early sets this to now,
    #: which also stops any email or SMS not yet sent.
    effective_until = models.DateTimeField(null=True, blank=True)
    #: How many it reached when it went out (see audience.reach_summary).
    reach = models.JSONField(default=dict, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "effective_from", "effective_until"], name="campaign_status_window_idx"),
        ]

    def __str__(self):
        return self.title

    @property
    def channels(self) -> list[str]:
        return [
            name
            for name, on in (("pop-up", self.by_popup), ("inbox", self.by_inbox), ("email", self.by_email), ("SMS", self.by_sms))
            if on
        ]


class DeliveryChannel(models.TextChoices):
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"


class DeliveryStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"
    #: Not sent on purpose: the person turned off marketing, or the campaign
    #: ended before it got to them.
    SKIPPED = "skipped", "Not sent"


class CampaignDelivery(models.Model):
    """One email or one text message of one campaign, to one address. A person
    in several schools, or several roles, still gets it once."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="deliveries")
    channel = models.CharField(max_length=8, choices=DeliveryChannel.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    #: The school this person was reached through - named in the email footer.
    school = models.ForeignKey("schools.School", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    #: The email address, or the phone number as 234XXXXXXXXXX.
    address = models.CharField(max_length=254)
    status = models.CharField(max_length=8, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING)
    #: Why it failed or was not sent, in a word or two ("opted_out", "ended",
    #: or the provider's own error).
    detail = models.CharField(max_length=200, blank=True)
    provider_reference = models.CharField(max_length=100, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    clicked_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["campaign", "channel", "address"], name="one_delivery_per_address"),
        ]
        indexes = [models.Index(fields=["status", "channel"], name="campaign_delivery_queue_idx")]


class CampaignView(models.Model):
    """Someone was shown a campaign's pop-up, and whether they pressed its button."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="views")
    membership = models.ForeignKey("schools.Membership", on_delete=models.CASCADE, related_name="+")
    seen_at = models.DateTimeField(auto_now_add=True)
    clicked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["campaign", "membership"], name="one_view_per_membership"),
        ]
