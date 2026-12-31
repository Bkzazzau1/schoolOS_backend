"""Prices (apps/printing/pricing.py): each band's edges, later price lists, rush, discount and deposit, and orders
keeping the price they were approved with."""

from datetime import date, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.errors import Rejected
from apps.printing import pricing
from apps.printing.models import PrintOrder, PrintPriceBand, PrintProduct

from .base import PrintTestCase

DAY = date(2027, 1, 10)


class PricingTests(TestCase):
    def setUp(self):
        self.product = PrintProduct.objects.create(
            code="test_cards", name="Test cards", kind="report_card",
            options={"paper": {"label": "Paper", "default": "standard", "choices": {"standard": "S", "premium": "P"}}},
        )
        for low, high, price in ((1, 99, 600), (100, 499, 500), (500, None, 450)):
            PrintPriceBand.objects.create(
                product=self.product, options_key="paper=standard", min_quantity=low, max_quantity=high,
                unit_price_minor=price * 100, unit_cost_minor=100, setup_minor=2000, delivery_minor=5000,
                rush_percent=25, starts_on=date(2027, 1, 1),
            )

    def unit(self, quantity, on=DAY, key="paper=standard"):
        found = pricing.price(self.product, key, quantity, rush=False, on=on)
        return found.unit_price_minor if found else None

    def test_each_band_edge(self):
        self.assertEqual([self.unit(n) for n in (1, 99, 100, 499, 500, 5000)],
                         [60000, 60000, 50000, 50000, 45000, 45000])
        self.assertIsNone(self.unit(0))

    def test_no_price_before_the_list_starts_or_for_choices_it_does_not_cover(self):
        self.assertIsNone(self.unit(10, on=date(2026, 12, 31)))
        self.assertIsNone(self.unit(10, key="paper=premium"))

    def test_a_later_price_list_takes_over_from_its_start_date_and_replaces_the_whole_list(self):
        PrintPriceBand.objects.create(product=self.product, options_key="paper=standard", min_quantity=1,
                                      max_quantity=None, unit_price_minor=70000, starts_on=date(2027, 2, 1))
        self.assertEqual(self.unit(150, on=date(2027, 1, 31)), 50000)
        self.assertEqual(self.unit(150, on=date(2027, 2, 1)), 70000)
        self.assertEqual(self.unit(5, on=date(2027, 2, 1)), 70000)

    def test_setup_rush_delivery_discount_and_deposit(self):
        found = pricing.price(self.product, "paper=standard", 3, rush=True, discount_minor=1000, on=DAY)
        subtotal = 3 * 60000 + 2000
        self.assertEqual(found.rush_minor, subtotal // 4)
        self.assertEqual(found.total_minor, subtotal + subtotal // 4 + 5000 - 1000)
        self.assertEqual(found.deposit_minor, (found.total_minor + 1) // 2)
        self.assertEqual(found.cost_minor, 300)

    @override_settings(PRINT_DEPOSIT_PERCENT=30)
    def test_the_deposit_is_rounded_up_to_the_kobo(self):
        PrintPriceBand.objects.filter(product=self.product).update(setup_minor=0, delivery_minor=1)
        found = pricing.price(self.product, "paper=standard", 1, rush=False, on=DAY)
        self.assertEqual((found.total_minor, found.deposit_minor), (60001, 18001))

    def test_a_discount_never_makes_it_less_than_nothing(self):
        found = pricing.price(self.product, "paper=standard", 1, rush=False, discount_minor=10**9, on=DAY)
        self.assertEqual(found.total_minor, 0)

    def test_choices(self):
        self.assertEqual(pricing.options_for(self.product, None), {"paper": "standard"})
        self.assertEqual(pricing.options_key({"paper": "premium", "finish": "matt"}), "finish=matt;paper=premium")
        for bad in ({"paper": "gold"}, {"ink": "red"}, "premium"):
            with self.assertRaises(Rejected):
                pricing.options_for(self.product, bad)


class OldOrdersKeepTheirPricesTests(PrintTestCase):
    def test_an_approved_order_keeps_its_price_when_the_price_list_changes(self):
        self.pupil(self.primary, "Amina", "Bello")
        order = self.approved(self.order())
        product = PrintProduct.objects.get(code="report_card")
        PrintPriceBand.objects.create(
            product=product, options_key="paper=standard", min_quantity=1, unit_price_minor=99900,
            starts_on=timezone.localdate() - timedelta(days=0),
        )
        PrintPriceBand.objects.filter(product=product, starts_on__lt=timezone.localdate()).update(unit_price_minor=1)
        self.assertEqual(self.detail(order)["price"]["unitPriceMinor"], 60000)
        self.assertEqual(PrintOrder.objects.get(id=order["id"]).total_minor, 60000 + 500000)
        # A new draft gets the new price.
        self.assertEqual(self.order()["price"]["unitPriceMinor"], 99900)
