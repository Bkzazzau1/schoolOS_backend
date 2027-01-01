import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.schools.models import Membership, School


class StaffInvitation(models.Model):
    """"This email may claim this staff record at this school, once, before this time."

    Only a hash of the link's secret is stored, so a copy of the database cannot be
    used to accept anyone's invitation. A staff record has at most one pending
    invitation: sending a new one revokes the old.
    """

    class Status(models.TextChoices):
        PENDING = "pending"
        ACCEPTED = "accepted"
        REVOKED = "revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="staff_invitations")
    #: The STAFF-... id of the staff record. Not a foreign key: staff records are
    #: synced JSON, not tables.
    staff_id = models.CharField(max_length=128)
    email = models.EmailField()
    #: The access role the person is given on accepting. Fixed when the invitation
    #: is made (from the approved proposal); the person never chooses it.
    role = models.CharField(max_length=20)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    #: When the mail server accepted the message. Not proof it was read.
    sent_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_membership = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "staff_id"], condition=Q(status="pending"), name="one_pending_invitation_per_staff"
            )
        ]
        indexes = [models.Index(fields=["school", "staff_id"])]

    def __str__(self):
        return f"{self.staff_id} <{self.email}> {self.status}"

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= timezone.now()

    @property
    def is_usable(self) -> bool:
        return self.status == self.Status.PENDING and not self.is_expired


class StaffLink(models.Model):
    """Which login is which staff member.

    One staff record has at most one login, and one login has at most one staff
    record, and the database enforces both. This is what makes "only the staff
    member can change their own bank details" true: the profile's
    `linkedMembershipId` is set from here, by the server, never by the app.
    """

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="staff_links")
    staff_id = models.CharField(max_length=128)
    membership = models.OneToOneField(Membership, on_delete=models.CASCADE, related_name="staff_link")
    linked_at = models.DateTimeField(auto_now_add=True)
    linked_via = models.ForeignKey(StaffInvitation, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    #: For a login made the moment the person was approved, with their phone number as
    #: the first password (apps.invitations.welcome): when the email telling them how
    #: to sign in was last accepted by the mail service. Not proof it was read.
    welcome_sent_at = models.DateTimeField(null=True, blank=True)
    #: The kind of error, when the last try to send that email failed. Never the password.
    welcome_error = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["school", "staff_id"], name="one_login_per_staff_record")]

    def __str__(self):
        return f"{self.staff_id} <- {self.membership_id}"


class InvitationEvent(models.Model):
    """Everything that happened to an invitation. Append-only. Never holds the link."""

    invitation = models.ForeignKey(StaffInvitation, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True)
    event = models.CharField(max_length=20)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["at", "id"]


class StaffJoinLink(models.Model):
    """A link that lets someone register themselves as staff, for the owner to approve.

    SHARED: one at a time per school, to copy into a WhatsApp group or anywhere. Anyone who opens it may register,
    and proves their email with a code before the owner sees them. EMAIL: sent to one address and used once; the
    link itself proves the inbox. Either way nobody becomes staff until the owner approves them.

    The link's secret is never stored: it is worked out again from the row's id and the server's secret key
    (tokens.join_token), so the app can show the shared link again, while a copy of the database opens nothing.
    """

    class Kind(models.TextChoices):
        SHARED = "shared"
        EMAIL = "email"

    class Status(models.TextChoices):
        ACTIVE = "active"
        USED = "used"
        REVOKED = "revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="staff_join_links")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    #: The address an EMAIL link was sent to; blank for a SHARED one.
    email = models.EmailField(blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    #: When the mail service accepted an EMAIL link's message. Not proof it was read.
    sent_at = models.DateTimeField(null=True, blank=True)
    #: The kind of error when sending it last failed. Never the link.
    send_error = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["school"], condition=Q(kind="shared", status="active"), name="one_active_shared_join_link"
            ),
            models.UniqueConstraint(
                fields=["school", "email"], condition=Q(kind="email", status="active"),
                name="one_active_join_invitation_per_email",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.email or ''} {self.status}"

    @property
    def is_usable(self) -> bool:
        return self.status == self.Status.ACTIVE and self.expires_at > timezone.now()


class StaffRegistration(models.Model):
    """Someone registering themselves as staff from a join link.

    UNCONFIRMED until they enter the code emailed to them (a shared link only); then PENDING, when it is also a staff
    proposal (`proposal_id`) that the owner approves or declines like any other. Approving makes their login with
    the password they chose, kept here only as a hash, and fills their staff file with what they entered. A declined
    registration keeps only the name and email; everything else is wiped. So is an approved one, once its details
    are on the staff file.
    """

    class Status(models.TextChoices):
        UNCONFIRMED = "unconfirmed"
        PENDING = "pending"
        APPROVED = "approved"
        DECLINED = "declined"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="staff_registrations")
    link = models.ForeignKey(StaffJoinLink, null=True, blank=True, on_delete=models.SET_NULL, related_name="registrations")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UNCONFIRMED)
    email = models.EmailField()
    name = models.CharField(max_length=250)
    #: The password they chose, as Django stores passwords (never the password itself). Blank once used or wiped.
    password_hash = models.CharField(max_length=128, blank=True)
    #: What they entered: phone, nin, jobTitle, workArea, personal, academics, payment. Wiped once decided.
    details = models.JSONField(default=dict, blank=True)
    code_hash = models.CharField(max_length=64, blank=True)
    code_expires_at = models.DateTimeField(null=True, blank=True)
    code_sent_at = models.DateTimeField(null=True, blank=True)
    #: Tries at the code now in use; a new code starts again at 0.
    code_attempts = models.PositiveSmallIntegerField(default=0)
    #: Codes sent for this registration, all of them: capped, so nobody can keep guessing or keep emailing someone.
    codes_sent = models.PositiveSmallIntegerField(default=0)
    proposal_id = models.CharField(max_length=128, blank=True)
    staff_id = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["school", "email"]), models.Index(fields=["school", "proposal_id"])]

    def __str__(self):
        return f"{self.name} <{self.email}> {self.status}"
