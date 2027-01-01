"""SkulGen Print packages (print.md 6, step 11): what a school's term includes for each pupil.

A package is in SkulGen's catalogue (Basic, Standard, Full) and lists how many of each product it includes for each
pupil. SkulGen staff give a school a package for one term in the console, once the school has paid SkulGen for it
(outside the app for now), with the number of pupils it covers. An order for that term uses what is left of it first,
and only the extra is charged (packages.py, pricing.py). Whatever is not used by the end of the term is lost.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.schools.models import School


class PrintPackage(models.Model):
    """One of SkulGen's packages."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True)
    #: Its quantities are not SkulGen's real ones yet (print.md 13): an order it covers has placeholder prices, so
    #: nobody pays one.
    placeholder = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class PrintPackageItem(models.Model):
    """How many of one product the package includes for each pupil, each term."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    package = models.ForeignKey(PrintPackage, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("printing.PrintProduct", on_delete=models.PROTECT, related_name="+")
    per_pupil = models.PositiveIntegerField()

    class Meta:
        ordering = ["package", "product__name"]
        constraints = [models.UniqueConstraint(fields=["package", "product"], name="print_package_item_once")]

    def __str__(self):
        return f"{self.package.name}: {self.per_pupil} {self.product.name.lower()} a pupil"


class PrintSchoolPackage(models.Model):
    """A school's package for one term, given by SkulGen staff. The term is the school's own (its id, name and dates
    are copied here when it is given, so printing never reads the academic records itself)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="+")
    package = models.ForeignKey(PrintPackage, on_delete=models.PROTECT, related_name="schools")
    term_id = models.CharField(max_length=128)
    term_name = models.CharField(max_length=80)
    session_name = models.CharField(max_length=120, blank=True)
    starts_on = models.DateField()
    ends_on = models.DateField()
    #: How many pupils the school paid for: each included quantity is this times the package's number a pupil.
    pupils = models.PositiveIntegerField()
    note = models.CharField(max_length=300, blank=True)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    assigned_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["school", "-starts_on"]
        constraints = [models.UniqueConstraint(fields=["school", "term_id"], name="print_school_package_one_a_term")]

    def __str__(self):
        return f"{self.school.name}: {self.package.name}, {self.term_name} {self.session_name}".strip()
