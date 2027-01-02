"""The packages a school chooses from, and their prices per student (docs/contracts/feature-packages.md).

Split out of models.py (this project's per-file line limit) and imported back there, like plan_models, so Django
still finds them as part of apps.billing.models.
"""

import uuid

from django.conf import settings
from django.db import models


class FeaturePackage(models.Model):
    """One package: a name, the features it includes (codes from apps.billing.features; the features every school
    has are in every package without being listed), and its prices over time (PackagePrice)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=32, unique=True)
    name = models.CharField(max_length=60)
    summary = models.CharField(max_length=240, blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    #: Feature codes (apps.billing.features.FEATURES). Unknown codes are ignored, never an error.
    features = models.JSONField(default=list, blank=True)
    #: A package no school can choose any more. Schools that paid for it keep it until their paid time ends.
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class PackagePrice(models.Model):
    """A package's price per student per term, from a moment on. Never edited: a new price closes the old one, so a
    bill can always say what it charged. A school is charged for at least `min_students`."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    package = models.ForeignKey(FeaturePackage, on_delete=models.PROTECT, related_name="prices")
    per_student_minor = models.PositiveBigIntegerField()
    min_students = models.PositiveIntegerField(default=50)
    currency = models.CharField(max_length=3, default="NGN")
    #: False for a placeholder price: shown, but nobody can pay it until SkulGen approves a real one.
    approved = models.BooleanField(default=False)
    effective_from = models.DateTimeField()
    effective_until = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["package__position", "-effective_from"]
        indexes = [models.Index(fields=["package", "effective_from"], name="billing_package_price_idx")]

    def __str__(self):
        return f"{self.package.name} · {self.per_student_minor} {self.currency} a student"
