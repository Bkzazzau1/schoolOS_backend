"""Puts SkulGen's approved prices into effect from now.

The prices the owner of SkulGen approved on 2026-12-22 for the platform without a fingerprint
terminal (terminals are ordered and paid for separately): a fixed price per school per term, by
number of students. A year is three terms with 10% off (apps.billing.school_plan). Above 2,000
students SkulGen quotes.

Any price step in effect now that is not one of these is closed from now (never deleted: bills
already made keep their own copy of what they charged), and any of these not yet in effect is
opened from now. Running it again changes nothing.

    python manage.py set_plan_prices            # show what would change
    python manage.py set_plan_prices --apply    # change it
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.billing.models import PricingBracket
from apps.billing.pricing import _time_window_q, close_pricing_bracket, create_pricing_bracket

#: (from, to, per term in kobo)
APPROVED_PRICES = (
    (1, 50, 2_000_000),
    (51, 100, 4_000_000),
    (101, 200, 6_000_000),
    (201, 300, 7_500_000),
    (301, 600, 12_000_000),
    (601, 1_000, 18_000_000),
    (1_001, 2_000, 25_000_000),
)


def _naira(kobo: int) -> str:
    return f"N{kobo // 100:,}"


class Command(BaseCommand):
    help = "Put SkulGen's approved per-term prices into effect from now."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Make the change (without it, only show it).")

    def handle(self, *args, apply=False, **options):
        now = timezone.now()
        current = list(
            PricingBracket.objects.filter(_time_window_q(now, from_field="effective_from", until_field="effective_until"))
            .order_by("min_students")
        )
        approved = set(APPROVED_PRICES)
        to_close = [b for b in current if (b.min_students, b.max_students, b.fixed_fee_minor) not in approved]
        kept = {(b.min_students, b.max_students, b.fixed_fee_minor) for b in current} & approved
        to_open = [row for row in APPROVED_PRICES if row not in kept]

        for b in to_close:
            self.stdout.write(f"close  {b.min_students}-{b.max_students or '+'} students  {_naira(b.fixed_fee_minor)} a term")
        for low, high, fee in to_open:
            self.stdout.write(f"open   {low}-{high} students  {_naira(fee)} a term")
        if not to_close and not to_open:
            self.stdout.write("The approved prices are already in effect.")
            return
        if not apply:
            self.stdout.write("Nothing changed. Run again with --apply to make this change.")
            return
        with transaction.atomic():
            for b in to_close:
                close_pricing_bracket(b, effective_until=now)
            for low, high, fee in to_open:
                create_pricing_bracket(min_students=low, max_students=high, fixed_fee_minor=fee, effective_from=now)
        self.stdout.write(self.style.SUCCESS(f"Done: {len(to_close)} closed, {len(to_open)} opened."))
