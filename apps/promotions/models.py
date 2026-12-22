"""Promo codes, invite (referral) codes, and the rewards they give: free months or a discount off a school's SkulGen bills.

A reward is always "percent_off off for N months" - free months are simply 100% off. It is spent month by month as bills are made
(apps.promotions.rewards.take_rewards, called by both of apps.billing's invoice-creating paths): a bill covering a 3-month term uses
up to 3 months of rewards, and each of those months gets at most one reward. Nothing here is school-fee money: these are SkulGen's
own charges to the school.

  PromoCode        a code SkulGen's staff make in the console (LAUNCH2027: 2 free months), entered by a school in the app
  ReferralCode     each school's own invite code; another school that joins with it is a Referral
  ReferralProgram  what an invite earns, for both schools (one row, edited in the console)
  Reward           what one school has to spend, from a promo code, an invite, or given by staff
  RewardUse        how much of a reward one bill used
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class ReferralProgram(models.Model):
    """What inviting a school earns. One row (pk=1); ReferralProgram.current() makes it the first time."""

    is_active = models.BooleanField(default=True)
    #: The inviting school's reward, given when the new school pays its first SkulGen bill (real money, not a ₦0 bill).
    referrer_percent_off = models.PositiveSmallIntegerField(default=100)
    referrer_months = models.PositiveSmallIntegerField(default=1)
    #: The new school's welcome reward, given when it joins with the code. 0 months: no welcome reward.
    welcome_percent_off = models.PositiveSmallIntegerField(default=100)
    welcome_months = models.PositiveSmallIntegerField(default=1)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls) -> "ReferralProgram":
        program, _ = cls.objects.get_or_create(pk=1)
        return program


class PromoCode(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    #: Capital letters and digits only (what a school types is matched the same way).
    code = models.CharField(max_length=20, unique=True)
    percent_off = models.PositiveSmallIntegerField()
    months = models.PositiveSmallIntegerField()
    #: For SkulGen's staff only: who the code is for, where it was announced.
    note = models.CharField(max_length=300, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    #: Only schools that have never had a SkulGen bill may use it.
    new_schools_only = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(percent_off__gte=1, percent_off__lte=100), name="promo_percent_1_to_100"),
            models.CheckConstraint(condition=Q(months__gte=1), name="promo_at_least_a_month"),
        ]

    def __str__(self):
        return self.code


class ReferralCode(models.Model):
    """A school's own invite code. Made the first time anyone asks for it (apps.promotions.codes.invite_code_for)."""

    school = models.OneToOneField("schools.School", on_delete=models.CASCADE, related_name="referral_code")
    code = models.CharField(max_length=20, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.code


class ReferralStatus(models.TextChoices):
    WAITING = "waiting", "Waiting for its first payment"
    REWARDED = "rewarded", "Rewarded"
    CANCELLED = "cancelled", "Cancelled"


class Referral(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    referrer = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="referrals_made")
    #: A school can join with one invite only.
    referred = models.OneToOneField("schools.School", on_delete=models.CASCADE, related_name="referred_by")
    code = models.CharField(max_length=20)
    #: "app" (typed when creating the school, or later on its Subscription page) or "website" (came through skulgen.com/?ref=).
    how = models.CharField(max_length=16, default="app")
    status = models.CharField(max_length=16, choices=ReferralStatus.choices, default=ReferralStatus.WAITING)
    rewarded_at = models.DateTimeField(null=True, blank=True)
    rewarding_invoice = models.ForeignKey("billing.BillingInvoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cancelled_reason = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=~Q(referrer=F("referred")), name="referral_not_self")]


class RewardSource(models.TextChoices):
    PROMO = "promo", "Promo code"
    REFERRAL = "referral", "Invited a school"
    WELCOME = "welcome", "Joined with an invite"
    GRANTED = "granted", "Given by SkulGen"


class Reward(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="rewards")
    percent_off = models.PositiveSmallIntegerField()
    months = models.PositiveSmallIntegerField()
    months_left = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=16, choices=RewardSource.choices)
    promo_code = models.ForeignKey(PromoCode, null=True, blank=True, on_delete=models.PROTECT, related_name="rewards")
    referral = models.ForeignKey(Referral, null=True, blank=True, on_delete=models.SET_NULL, related_name="rewards")
    #: Why staff gave it (required for "granted").
    note = models.CharField(max_length=300, blank=True)
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cancelled_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(percent_off__gte=1, percent_off__lte=100), name="reward_percent_1_to_100"),
            models.CheckConstraint(condition=Q(months__gte=1), name="reward_at_least_a_month"),
            models.CheckConstraint(condition=Q(months_left__lte=F("months")), name="reward_left_within_given"),
        ]
        indexes = [models.Index(fields=["school", "cancelled_at"], name="promo_reward_school_idx")]

    @property
    def status(self) -> str:
        if self.cancelled_at:
            return "cancelled"
        return "active" if self.months_left else "used"

    def __str__(self):
        return f"{self.school} · {self.percent_off}% · {self.months_left}/{self.months}"


class RewardUse(models.Model):
    reward = models.ForeignKey(Reward, on_delete=models.CASCADE, related_name="uses")
    invoice = models.ForeignKey("billing.BillingInvoice", on_delete=models.PROTECT, related_name="reward_uses")
    months = models.PositiveSmallIntegerField()
    amount_minor = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["reward", "invoice"], name="one_use_per_reward_per_bill")]


class PromoRedemption(models.Model):
    promo_code = models.ForeignKey(PromoCode, on_delete=models.PROTECT, related_name="redemptions")
    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="promo_redemptions")
    reward = models.OneToOneField(Reward, on_delete=models.CASCADE, related_name="redemption")
    redeemed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["promo_code", "school"], name="a_school_uses_a_code_once")]
