"""Packages priced per student, and what a school may use because of what it paid (docs/contracts/feature-packages.md).

Decided by the owner of SkulGen on 2027-01-02: a school picks one of a few packages (Basic, Standard, Premium...),
each a set of features with its own price per student per term, charged for at least 50 students. A year is three
terms less 10%. Features the school's package does not include are hidden from its menus, and the server refuses new
work in them, but a school never loses sight of what it already has (reading stays open).

What a school may use right now:

- everything, while it has no SkulGen account (older schools), during its free start (complimentary schools too),
  with an enterprise agreement, or with a paid bill from before packages (those paid for everything);
- its package's features and the features every school has, when it has a paid bill for a package;
- only the features every school has, when its free start is over and nothing is paid.

None of it is enforced until SkulGen switches the locks on (settings.PREMIUM_ENFORCEMENT_ENABLED).
"""

from dataclasses import dataclass, replace

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import features as catalog
from .models import BillingInvoice, InvoiceStatus
from .package_models import FeaturePackage, PackagePrice
from .pricing import (
    ANNUAL_DISCOUNT_DENOMINATOR,
    ANNUAL_DISCOUNT_NUMERATOR,
    FeeResult,
    PricingPolicyUndefined,
    _time_window_q,
    active_enterprise_agreement_for,
)

DEFAULT_MIN_STUDENTS = 50
YEAR_TERMS = 3


class PackageProblem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# -- packages and prices ----------------------------------------------------------------------------------------------

def current_price(package: FeaturePackage, as_of=None) -> PackagePrice | None:
    as_of = as_of or timezone.now()
    return (package.prices.filter(_time_window_q(as_of, from_field="effective_from", until_field="effective_until"))
            .order_by("-effective_from").first())


def choosable(as_of=None) -> list[tuple[FeaturePackage, PackagePrice]]:
    """The packages a school can choose now: active, with a price in effect, in their order."""
    as_of = as_of or timezone.now()
    rows = []
    for package in FeaturePackage.objects.filter(is_active=True).order_by("position", "name"):
        price = current_price(package, as_of)
        if price is not None:
            rows.append((package, price))
    return rows


def package_features(package: FeaturePackage | None) -> frozenset[str]:
    """What a package gives: the features it lists that exist, and the features every school has."""
    listed = set(package.features or []) if package is not None else set()
    return frozenset((listed & catalog.sellable_codes()) | catalog.core_codes())


def set_price(package: FeaturePackage, *, per_student_minor: int, min_students: int = DEFAULT_MIN_STUDENTS,
              approved: bool, actor=None, as_of=None) -> PackagePrice:
    """A new price for a package from now; the one in effect is closed (never edited or deleted)."""
    if per_student_minor <= 0:
        raise PackageProblem("A price per student must be more than zero.")
    if min_students < 1:
        raise PackageProblem("Charge for at least one student.")
    as_of = as_of or timezone.now()
    with transaction.atomic():
        FeaturePackage.objects.select_for_update().get(pk=package.pk)
        package.prices.filter(_time_window_q(as_of, from_field="effective_from", until_field="effective_until")
                              ).update(effective_until=as_of)
        return PackagePrice.objects.create(
            package=package, per_student_minor=per_student_minor, min_students=min_students, approved=approved,
            effective_from=as_of, created_by=actor)


# -- what a package costs a school ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PackageFee:
    fee: FeeResult
    package: FeaturePackage | None  # None with an enterprise agreement
    price: PackagePrice | None
    charged_students: int


def term_fee(school, package: FeaturePackage, *, students: int, as_of=None) -> PackageFee:
    """One term of this package for this school, before yearly savings, discounts or rewards. An enterprise
    agreement, when the school has one, is its price whatever the package."""
    as_of = as_of or timezone.now()
    agreement = active_enterprise_agreement_for(school, as_of=as_of)
    if agreement is not None:
        fee = FeeResult(
            fixed_fee_minor=agreement.fixed_fee_minor, currency=agreement.currency, source="enterprise",
            bracket_id=None, enterprise_agreement_id=str(agreement.id), min_students=None, max_students=None,
            gross_fee_minor=agreement.fixed_fee_minor, term_count=1)
        return PackageFee(fee, None, None, students)
    price = current_price(package, as_of)
    if price is None:
        raise PricingPolicyUndefined(f"{package.name} has no price yet.")
    charged = max(students, price.min_students)
    amount = price.per_student_minor * charged
    fee = FeeResult(
        fixed_fee_minor=amount, currency=price.currency, source="package", bracket_id=None,
        enterprise_agreement_id=None, min_students=None, max_students=None, gross_fee_minor=amount, term_count=1)
    return PackageFee(fee, package, price, charged)


def for_cadence(fee: FeeResult, cadence: str) -> FeeResult:
    if cadence != "year":
        return fee
    gross = fee.fixed_fee_minor * YEAR_TERMS
    net = gross * ANNUAL_DISCOUNT_NUMERATOR // ANNUAL_DISCOUNT_DENOMINATOR
    return replace(fee, fixed_fee_minor=net, gross_fee_minor=gross, discount_minor=gross - net, term_count=YEAR_TERMS)


# -- what a school may use --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class InForce:
    #: everything, package or basics
    mode: str
    #: no_account, free_start, enterprise, paid_before_packages, paid, unpaid
    reason: str
    package: FeaturePackage | None = None
    invoice: BillingInvoice | None = None

    @property
    def features(self) -> frozenset[str] | None:
        """The features usable now; None means all of them."""
        if self.mode == "everything":
            return None
        if self.mode == "package":
            return package_features(self.package)
        return catalog.core_codes()


def in_force(school, *, as_of=None) -> InForce:
    from .premium_access import current_school_invoice, in_free_start

    as_of = as_of or timezone.now()
    if school.organization_id is None:
        return InForce("everything", "no_account")
    if in_free_start(school, as_of=as_of):
        return InForce("everything", "free_start")
    invoice = current_school_invoice(school, as_of=as_of)
    if invoice is not None and invoice.status == InvoiceStatus.PAID:
        meta = invoice.metadata or {}
        if meta.get("pricingMode") == "enterprise":
            return InForce("everything", "enterprise", invoice=invoice)
        code = meta.get("packageCode")
        package = FeaturePackage.objects.filter(code=code).first() if code else None
        if package is None:
            # Paid before packages existed (everything was in the one plan), or for a package since removed.
            return InForce("everything", "paid_before_packages", invoice=invoice)
        return InForce("package", "paid", package=package, invoice=invoice)
    return InForce("basics", "unpaid")


def _remembered(school, as_of=None) -> InForce:
    """in_force() once per school object and request: menus and every sync change ask it."""
    if as_of is not None:
        return in_force(school, as_of=as_of)
    cached = getattr(school, "_package_in_force", None)
    if cached is None:
        cached = in_force(school)
        school._package_in_force = cached
    return cached


def enforced() -> bool:
    return bool(settings.PREMIUM_ENFORCEMENT_ENABLED)


def hidden_activities(school) -> set[str]:
    """The app screens this school's people do not see, because its package does not include them."""
    if not enforced():
        return set()
    usable = _remembered(school).features
    if usable is None:
        return set()
    return catalog.activities_outside(usable)


def allows(school, code: str, *, as_of=None) -> bool:
    usable = _remembered(school, as_of).features
    return usable is None or code in usable


def refusal_for_change(school, entity_type: str) -> str | None:
    """Why a change to this kind of record is refused because of the school's package, or None. Only while the locks
    are on; reading is never refused."""
    if not enforced():
        return None
    feature = catalog.feature_for_entity(entity_type)
    if feature is None or allows(school, feature.code):
        return None
    return not_included_message(feature)


def require_feature(school, code: str) -> None:
    """For server views reached without a screen grant: refuses new work in a feature the school's package does not
    include (only while the locks are on). Never for reading."""
    from rest_framework.exceptions import PermissionDenied

    if not enforced() or allows(school, code):
        return
    raise PermissionDenied(not_included_message(catalog.BY_CODE[code]))


def not_included_message(feature) -> str:
    # Says nothing about paying or where to pay: the Android app may not point anyone to a way of paying.
    return f"{feature.name} is not in your school's SkulGen package."


# -- describing them ---------------------------------------------------------------------------------------------------

def describe_feature(feature) -> dict:
    return {"code": feature.code, "name": feature.name, "summary": feature.summary, "group": feature.group,
            "core": feature.core, "addOn": feature.add_on}


def catalog_rows() -> list[dict]:
    """Every feature SkulGen gives a school, in the order it is shown, with the packages that include it."""
    packages = list(FeaturePackage.objects.filter(is_active=True).order_by("position", "name"))
    rows = []
    for feature in catalog.FEATURES:
        row = describe_feature(feature)
        row["inPackages"] = [p.code for p in packages if feature.core or feature.code in package_features(p)]
        rows.append(row)
    return rows


def describe_package(package: FeaturePackage, price: PackagePrice | None) -> dict:
    return {
        "code": package.code, "name": package.name, "summary": package.summary, "position": package.position,
        "features": sorted(package_features(package) - catalog.core_codes()),
        "perStudentMinor": price.per_student_minor if price else None,
        "minStudents": price.min_students if price else None,
        "currency": price.currency if price else "NGN",
        "approved": bool(price and price.approved),
    }
