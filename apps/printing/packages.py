"""What a school's SkulGen Print package covers, and how much of it is left (print.md 6, step 11).

- An order with a term uses the school's package for that term, even once the term has ended (report cards are
  printed when it ends). An order with no term (blank exam sheets) uses the package whose term holds the day it is
  priced.
- A package includes, of each product it lists, its number a pupil times the pupils it covers. Each approved order
  that is not cancelled has used its `included_quantity`; what is left is the rest, never below nothing.
- An order uses what is left first: included = the smaller of its quantity and what is left. Only the extra is
  charged (pricing.py). Taking an approval back, or cancelling, gives its share back.
- Approving locks the package, so two orders approved at once cannot both use the last of it.
- Nothing carries over to the next term. SkulGen staff give and change a school's package in the console (`assign`,
  `remove`): the school pays SkulGen for it outside the app for now, and the app only shows it.
"""

from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.errors import Rejected

from . import access
from .constants import State
from .models import PrintOrder, PrintPackage, PrintSchoolPackage

MAX_PUPILS = 100_000
MAX_PACKAGE_NOTE = 300


@dataclass(frozen=True)
class SchoolTerm:
    """A school term, as the console reads it from the school's academic records."""

    id: str
    name: str
    session: str
    starts_on: date
    ends_on: date


def for_order(order, *, lock: bool = False, on: date | None = None) -> PrintSchoolPackage | None:
    """The school's package for the order's term (or, with no term, for the day), whatever it lists."""
    found = PrintSchoolPackage.objects.select_for_update() if lock else PrintSchoolPackage.objects.all()
    if order.term_id:
        return found.filter(school_id=order.school_id, term_id=order.term_id).first()
    on = on or timezone.localdate()
    return found.filter(school_id=order.school_id, starts_on__lte=on, ends_on__gte=on).order_by("-starts_on").first()


def per_pupil(school_package: PrintSchoolPackage, product) -> int:
    return school_package.package.items.filter(product=product).values_list("per_pupil", flat=True).first() or 0


def allowance(school_package: PrintSchoolPackage, product) -> int:
    """How many of the product the package includes this term."""
    return per_pupil(school_package, product) * school_package.pupils


def used(school_package: PrintSchoolPackage, product, *, excluding=None) -> int:
    """How many of them approved orders have used (a cancelled one gave its share back)."""
    orders = PrintOrder.objects.filter(package=school_package, product=product, approved_at__isnull=False) \
        .exclude(state=State.CANCELLED)
    if excluding is not None:
        orders = orders.exclude(pk=excluding.pk)
    return orders.aggregate(n=Sum("included_quantity"))["n"] or 0


def left(school_package: PrintSchoolPackage, product, *, excluding=None) -> int:
    return max(0, allowance(school_package, product) - used(school_package, product, excluding=excluding))


def covers(order, *, lock: bool = False) -> tuple[PrintSchoolPackage | None, int]:
    """The package that covers this order, and how many of it it covers now: (None, 0) when the school has no
    package for the term, or its package does not list this product."""
    school_package = for_order(order, lock=lock)
    if school_package is None or not per_pupil(school_package, order.product):
        return None, 0
    return school_package, max(0, min(order.quantity, left(school_package, order.product, excluding=order)))


def brief(school_package: PrintSchoolPackage | None) -> dict | None:
    """The package an order's price names, for the school."""
    if school_package is None:
        return None
    return {"name": school_package.package.name, "term": school_package.term_name,
            "session": school_package.session_name, "placeholder": school_package.package.placeholder}


def summary(school_package: PrintSchoolPackage) -> dict:
    """A school's package for one term, with what it includes, what its orders used and what is left."""
    items = []
    for item in school_package.package.items.select_related("product").order_by("product__name"):
        included = item.per_pupil * school_package.pupils
        taken = used(school_package, item.product)
        items.append({"product": item.product.code, "name": item.product.name, "unit": item.product.unit,
                      "perPupil": item.per_pupil, "included": included, "used": taken,
                      "left": max(0, included - taken)})
    package = school_package.package
    return {
        "id": str(school_package.id), "code": package.code, "name": package.name, "description": package.description,
        "placeholder": package.placeholder,
        "term": {"id": school_package.term_id, "name": school_package.term_name,
                 "session": school_package.session_name},
        "startsOn": school_package.starts_on.isoformat(), "endsOn": school_package.ends_on.isoformat(),
        "pupils": school_package.pupils, "items": items,
    }


def of_school(school, *, limit: int = 6) -> list[PrintSchoolPackage]:
    """The school's packages, the latest term first."""
    return list(PrintSchoolPackage.objects.filter(school=school).select_related("package")
                .order_by("-starts_on")[:limit])


# -- SkulGen staff ---------------------------------------------------------------------------------------------


def _pupils(value) -> int:
    try:
        pupils = int(str(value).strip())
    except (TypeError, ValueError):
        pupils = 0
    if not 1 <= pupils <= MAX_PUPILS:
        raise Rejected(f"Say how many pupils the package is for (1 to {MAX_PUPILS:,}).")
    return pupils


@transaction.atomic
def assign(staff_user, school, term: SchoolTerm, *, package_code: str, pupils, note: str = "") -> PrintSchoolPackage:
    """Give the school a package for the term, or change the one it has. Orders already approved keep their price;
    what is left is worked out again (never below nothing)."""
    access.require_staff(staff_user)
    package = PrintPackage.objects.filter(code=(package_code or "").strip(), is_active=True).first()
    if package is None:
        raise Rejected("Choose a package.")
    facts = {
        "package": package, "term_name": term.name[:80], "session_name": (term.session or "")[:120],
        "starts_on": term.starts_on, "ends_on": term.ends_on, "pupils": _pupils(pupils),
        "note": (note or "").strip()[:MAX_PACKAGE_NOTE], "assigned_by": staff_user, "assigned_at": timezone.now(),
    }
    found = PrintSchoolPackage.objects.select_for_update().filter(school=school, term_id=term.id).first()
    if found is None:
        return PrintSchoolPackage.objects.create(school=school, term_id=term.id, **facts)
    for field, value in facts.items():
        setattr(found, field, value)
    found.save()
    return found


@transaction.atomic
def remove(staff_user, school, school_package_id) -> PrintSchoolPackage:
    """Take a package given by mistake away. One that an order has used stays: change it instead."""
    access.require_staff(staff_user)
    try:
        found = PrintSchoolPackage.objects.select_for_update().filter(school=school, id=school_package_id).first()
    except (ValueError, TypeError, ValidationError):
        found = None
    if found is None:
        raise Rejected("There is no such package.")
    if PrintOrder.objects.filter(package=found).exists():
        raise Rejected("An order has used this package, so it stays. Change the package or its pupils instead.")
    found.delete()
    return found
