"""What an order costs. The server works it out from the price list; the app never sends a price.

A product's price list is its bands for one set of choices. The list in force on a day is the bands with the latest
start date on or before that day; within it, the band whose quantity range holds the order's quantity gives the price
of each one. The whole order is printed, so its band is for the whole quantity, the part the school's package covers
too (packages.py). Then:

    charged  = quantity - what the package covers (nothing without a package)
    subtotal = unit price x charged + setup (setup only when something is charged)
    rush     = (unit price x quantity + setup) x rush percent, when the school asks for it sooner: hurrying is for the
               whole order, the part the package covers too (rounded to the nearest kobo)
    total    = subtotal + rush + delivery - discount (never below nothing): delivery is always charged
    deposit  = total x the deposit percent, rounded up to the kobo (settings.PRINT_DEPOSIT_PERCENT)
    cost     = the printer's unit cost x quantity: SkulGen pays the printer for all of it

A reprint of the printer's mistake, or of damage on the way, is free (`free`): nothing at all is charged, delivery
included, and it is never a placeholder price (reprints.py).
"""

from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.utils import timezone

from apps.core.errors import Rejected

from . import packages
from .models import PrintPriceBand, PrintProduct


@dataclass(frozen=True)
class Price:
    band: PrintPriceBand
    quantity: int
    unit_price_minor: int
    setup_minor: int
    delivery_minor: int
    rush_minor: int
    discount_minor: int
    total_minor: int
    deposit_percent: int
    deposit_minor: int
    #: The printer's cost of the whole order: for SkulGen only.
    cost_minor: int
    currency: str
    placeholder: bool
    #: How many of the order the school's package covers: they are not charged.
    included_quantity: int = 0
    #: The school's package that covers them (a PrintSchoolPackage), when one does.
    package: object = None
    #: A reprint at SkulGen's cost: nothing is charged.
    free: bool = False

    @property
    def charged_quantity(self) -> int:
        return 0 if self.free else self.quantity - self.included_quantity


def options_for(product: PrintProduct, chosen) -> dict:
    """The choices for this product, checked against what it offers, with every default filled in."""
    if chosen is None:
        chosen = {}
    if not isinstance(chosen, dict):
        raise Rejected("options must be an object.")
    offered = product.options or {}
    unknown = sorted(set(chosen) - set(offered))
    if unknown:
        raise Rejected(f"{product.name} has no choice called {unknown[0]}.")
    out = {}
    for key, spec in offered.items():
        value = chosen.get(key, spec.get("default"))
        if value not in (spec.get("choices") or {}):
            raise Rejected(f"{spec.get('label', key)}: that is not one of the choices.")
        out[key] = value
    return out


def options_key(options: dict) -> str:
    """{"paper": "premium", "sides": "two"} -> "paper=premium;sides=two"."""
    return ";".join(f"{key}={options[key]}" for key in sorted(options))


def price_list(product: PrintProduct, key: str, on: date | None = None) -> list[PrintPriceBand]:
    """The bands in force on that day, smallest quantity first."""
    on = on or timezone.localdate()
    bands = PrintPriceBand.objects.filter(product=product, options_key=key, starts_on__lte=on)
    latest = bands.order_by("-starts_on").values_list("starts_on", flat=True).first()
    if latest is None:
        return []
    return list(bands.filter(starts_on=latest).order_by("min_quantity"))


def band_for(product: PrintProduct, key: str, quantity: int, on: date | None = None) -> PrintPriceBand | None:
    for band in reversed(price_list(product, key, on)):
        if band.min_quantity <= quantity and (band.max_quantity is None or quantity <= band.max_quantity):
            return band
    return None


def deposit_percent() -> int:
    return max(0, min(100, int(getattr(settings, "PRINT_DEPOSIT_PERCENT", 50))))


def price(product: PrintProduct, key: str, quantity: int, *, rush: bool, discount_minor: int = 0,
          on: date | None = None, included: int = 0, package=None, free: bool = False) -> Price | None:
    """The price of this many, `included` of them covered by the school's `package`, or None when the price list
    has none for it. A package whose quantities are placeholders makes the price one too."""
    if quantity < 1:
        return None
    band = band_for(product, key, quantity, on)
    if band is None:
        return None
    if free:
        return Price(
            band=band, quantity=quantity, unit_price_minor=band.unit_price_minor, setup_minor=0, delivery_minor=0,
            rush_minor=0, discount_minor=0, total_minor=0, deposit_percent=deposit_percent(), deposit_minor=0,
            cost_minor=band.unit_cost_minor * quantity, currency=band.currency, placeholder=False, free=True,
        )
    included = max(0, min(int(included), quantity))
    charged = quantity - included
    setup = band.setup_minor if charged else 0
    subtotal = band.unit_price_minor * charged + setup
    printing = band.unit_price_minor * quantity + band.setup_minor
    rush_minor = (printing * band.rush_percent + 50) // 100 if rush else 0
    discount = max(0, int(discount_minor))
    total = max(0, subtotal + rush_minor + band.delivery_minor - discount)
    percent = deposit_percent()
    return Price(
        band=band, quantity=quantity, unit_price_minor=band.unit_price_minor, setup_minor=setup,
        delivery_minor=band.delivery_minor, rush_minor=rush_minor, discount_minor=discount, total_minor=total,
        deposit_percent=percent, deposit_minor=(total * percent + 99) // 100,
        cost_minor=band.unit_cost_minor * quantity, currency=band.currency,
        placeholder=band.placeholder or bool(package is not None and package.package.placeholder),
        included_quantity=included, package=package,
    )


def school_view(found: Price | None, *, final: bool = False) -> dict | None:
    """The price as the school sees it: never the printer's cost."""
    if found is None:
        return None
    return {
        "currency": found.currency, "quantity": found.quantity, "unitPriceMinor": found.unit_price_minor,
        "setupMinor": found.setup_minor, "deliveryMinor": found.delivery_minor, "rushMinor": found.rush_minor,
        "discountMinor": found.discount_minor, "totalMinor": found.total_minor,
        "depositPercent": found.deposit_percent, "depositMinor": found.deposit_minor,
        "placeholder": found.placeholder, "final": final,
        "includedQuantity": found.included_quantity, "chargedQuantity": found.charged_quantity,
        "package": packages.brief(found.package), "free": found.free,
    }


def list_view(product: PrintProduct, key: str, on: date | None = None) -> list[dict]:
    return [
        {"minQuantity": band.min_quantity, "maxQuantity": band.max_quantity, "unitPriceMinor": band.unit_price_minor,
         "setupMinor": band.setup_minor, "deliveryMinor": band.delivery_minor, "rushPercent": band.rush_percent,
         "currency": band.currency, "placeholder": band.placeholder}
        for band in price_list(product, key, on)
    ]
