"""A school's free start: the first 30 days of SkulGen, with every feature open, before it pays.
Split out of models.py (this project's per-file line limit) and imported back there, like
pricing_models, so Django still finds it as part of apps.billing.models."""

from django.db import models


class SchoolFreeStart(models.Model):
    """When this school's free start ends. Given when a school signs up (and to the schools
    that already existed when plans began); a school without one has no free start at all.

    Until it ends, the features a paid plan unlocks stay open even though nothing is paid.
    The owner may pay at any time - paying early simply starts the paid time. The reminder
    stamps keep the "ends in 7 days" and "ends tomorrow" emails to one each.
    """

    school = models.OneToOneField(
        "schools.School",
        on_delete=models.CASCADE,
        related_name="free_start",
    )
    ends_at = models.DateTimeField()
    #: Why this school's free start is not the usual 30 days, if it isn't (the review school, a
    #: school given more time by SkulGen staff). Blank for the ordinary case.
    note = models.CharField(max_length=200, blank=True)
    reminded_week_at = models.DateTimeField(null=True, blank=True)
    reminded_day_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["ends_at"], name="billing_free_start_ends_idx")]

    def __str__(self):
        return f"{self.school} · free until {self.ends_at:%Y-%m-%d}"
