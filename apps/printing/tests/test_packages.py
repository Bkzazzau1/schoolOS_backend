"""SkulGen Print packages (print.md 6, step 11): an order inside the school's package is free, and only the extra is
charged. Delivery always is, rush is for the whole order, a cancelled or unapproved order gives its share back, and
nothing carries over to another term."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.exceptions import PermissionDenied

from apps.academics.models import AcademicTerm
from apps.core.errors import Rejected
from apps.printing import packages, pricing
from apps.printing.models import (
    PrintOrder, PrintPackage, PrintPackageItem, PrintPriceBand, PrintProduct, PrintSchoolPackage, PrintSchoolSetting,
)

from .base import PrintTestCase

#: The placeholder report card price (printing.0002): ₦600 a card under 100, ₦5,000 delivery, rush 25%.
CARD, DELIVERY = 60000, 500000


def term_of(term) -> packages.SchoolTerm:
    return packages.SchoolTerm(id=str(term.id), name=term.name, session=term.session.name, starts_on=term.starts_on,
                               ends_on=term.ends_on)


class PackageOrderTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.staff_user = get_user_model().objects.create_user("ops@skulgen.com", "x-unused-x", is_staff=True)
        self.amina = self.pupil(self.primary, "Amina", "Bello")
        self.musa = self.pupil(self.primary, "Musa", "Danjuma")
        self.zainab = self.pupil(self.primary, "Zainab", "Umar")

    def give(self, pupils, code="standard", term=None):
        return packages.assign(self.staff_user, self.school, term_of(term or self.term), package_code=code,
                               pupils=pupils)

    def price(self, order):
        return self.detail(order)["price"]

    def test_the_catalogue_starts_with_three_placeholder_packages(self):
        found = {p.code: p for p in PrintPackage.objects.all()}
        self.assertEqual(list(found), ["basic", "standard", "full"])
        self.assertTrue(all(p.placeholder for p in found.values()))
        self.assertFalse(found["basic"].items.exists())
        standard = {i.product.code: i.per_pupil for i in found["standard"].items.select_related("product")}
        self.assertEqual(standard, {"report_card": 1, "answer_booklet": 10, "objective_sheet": 10, "graph_sheet": 2})

    def test_an_order_inside_the_package_is_free_and_only_the_extra_is_charged(self):
        self.give(pupils=2)
        order = self.order()
        price = order["price"]
        self.assertEqual((price["quantity"], price["includedQuantity"], price["chargedQuantity"]), (3, 2, 1))
        self.assertEqual(price["totalMinor"], CARD + DELIVERY)
        self.assertEqual(price["package"], {"name": "Standard", "term": "First Term", "session": "2026/2027",
                                            "placeholder": True})
        self.assertTrue(price["placeholder"])
        approved = self.approved(order)
        self.assertEqual((approved["price"]["includedQuantity"], approved["price"]["totalMinor"]), (2, CARD + DELIVERY))
        self.assertTrue(approved["price"]["final"])
        stored = PrintOrder.objects.get(id=order["id"])
        self.assertEqual((stored.included_quantity, stored.package.package.code), (2, "standard"))
        self.assertEqual(stored.cost_minor, 3 * stored.price_band.unit_cost_minor)
        # The package is used up: the next order for the term is charged in full.
        self.pupil(self.jss, "Bala", "Sani")
        second = self.order([self.jss])
        self.assertEqual((second["price"]["includedQuantity"], second["price"]["totalMinor"]), (0, CARD + DELIVERY))

    def test_a_whole_order_inside_the_package_pays_only_delivery(self):
        self.give(pupils=40)
        price = self.order()["price"]
        self.assertEqual((price["includedQuantity"], price["chargedQuantity"]), (3, 0))
        self.assertEqual((price["unitPriceMinor"], price["setupMinor"], price["totalMinor"]), (CARD, 0, DELIVERY))

    def test_rush_is_for_the_whole_order_the_part_the_package_covers_too(self):
        self.give(pupils=40)
        price = self.order(rush=True)["price"]
        self.assertEqual(price["rushMinor"], 3 * CARD * 25 // 100)
        self.assertEqual(price["totalMinor"], 3 * CARD * 25 // 100 + DELIVERY)

    def test_a_package_that_does_not_include_the_product_changes_nothing(self):
        self.give(pupils=40, code="basic")
        price = self.order()["price"]
        self.assertEqual((price["includedQuantity"], price["package"], price["totalMinor"]), (0, None, 3 * CARD + DELIVERY))

    def test_nothing_carries_over_to_another_term(self):
        second = AcademicTerm.objects.create(session=self.session, code="t2", name="Second Term", sequence=2,
                                             starts_on=self.term.ends_on + timedelta(days=14),
                                             ends_on=self.term.ends_on + timedelta(days=90))
        self.give(pupils=40, term=second)
        price = self.order()["price"]
        self.assertEqual((price["includedQuantity"], price["package"]), (0, None))
        self.give(pupils=40)
        self.assertEqual(self.price(self.order())["includedQuantity"], 3)

    def test_taking_the_approval_back_or_cancelling_gives_the_share_back(self):
        self.give(pupils=3)
        first = self.order()
        self.approved(first)
        self.pupil(self.jss, "Bala", "Sani")
        second = self.order([self.jss])
        self.assertEqual(self.price(second)["includedQuantity"], 0)
        self.act(first, "withdraw-approval", {"reason": "Wrong paper"})
        stored = PrintOrder.objects.get(id=first["id"])
        self.assertEqual((stored.package, stored.included_quantity), (None, 0))
        self.assertEqual(self.price(second)["includedQuantity"], 1)
        self.act(first, "approve", {"expectedTotalMinor": self.price(first)["totalMinor"]})
        self.assertEqual(self.price(second)["includedQuantity"], 0)
        self.act(first, "cancel", {"reason": "Ordered twice"})
        self.assertEqual(self.price(second)["includedQuantity"], 1)

    def test_approving_uses_what_is_left_then_not_what_the_draft_showed(self):
        self.give(pupils=3)
        first = self.order()
        ready = self.made(first)
        self.assertEqual(ready["price"]["totalMinor"], DELIVERY)
        # Another order for the term is approved first and uses one of the three.
        self.pupil(self.jss, "Bala", "Sani")
        second = self.order([self.jss])
        self.approved(second)
        stale = self.post(f"orders/{first['id']}/approve/", {"expectedTotalMinor": DELIVERY})
        self.assertEqual((stale.status_code, stale.json()["code"]), (422, "price_changed"))
        self.assertIn("₦5,600", stale.json()["message"])
        approved = self.act(first, "approve", {"expectedTotalMinor": CARD + DELIVERY})
        self.assertEqual(approved["price"]["includedQuantity"], 2)

    def test_changing_the_package_keeps_the_prices_already_approved(self):
        self.give(pupils=3)
        order = self.order()
        self.approved(order)
        self.give(pupils=1)
        self.assertEqual(PrintOrder.objects.get(id=order["id"]).total_minor, DELIVERY)
        summary = packages.summary(PrintSchoolPackage.objects.get(school=self.school))
        cards = next(item for item in summary["items"] if item["product"] == "report_card")
        self.assertEqual((cards["included"], cards["used"], cards["left"]), (1, 3, 0))

    def test_a_blank_order_uses_the_package_of_the_term_it_is_priced_in(self):
        self.give(pupils=2)
        self._requests += 1
        response = self.post("orders/", {"requestId": "blank-1", "product": "objective_sheet", "sheetKind": "blank",
                                         "quantity": 30})
        self.assertEqual(response.status_code, 201, response.content)
        price = response.json()["price"]
        # Ten objective sheets a pupil for two pupils: 20 of the 30 free, ₦35 each for the other ten.
        self.assertEqual((price["includedQuantity"], price["totalMinor"]), (20, 10 * 3500 + DELIVERY))

    def test_the_school_sees_its_package_and_what_is_left(self):
        self.assertEqual(self.get("packages/").json(), {"packages": []})
        self.give(pupils=2)
        self.approved(self.order())
        body = self.get("packages/").json()
        self.assertEqual(len(body["packages"]), 1)
        found = body["packages"][0]
        self.assertEqual((found["name"], found["pupils"], found["term"]["name"], found["placeholder"]),
                         ("Standard", 2, "First Term", True))
        cards = next(item for item in found["items"] if item["product"] == "report_card")
        self.assertEqual((cards["perPupil"], cards["included"], cards["used"], cards["left"]), (1, 2, 2, 0))
        booklets = next(item for item in found["items"] if item["product"] == "answer_booklet")
        self.assertEqual((booklets["included"], booklets["left"]), (20, 20))
        self.assertNotIn("note", found)
        # Nobody from another school, and nobody in the school who does not follow print orders.
        self.assertEqual(self.get("packages/", who=self.other_owner).status_code, 403)
        self.assertEqual(self.get("packages/", who=self.members["teacher"]).status_code, 403)
        PrintSchoolSetting.objects.create(school=self.other_school, enabled=True)
        self.assertEqual(self.get("packages/", who=self.other_owner, school=self.other_school).json(), {"packages": []})

    def test_only_skulgen_staff_give_or_take_away_a_package(self):
        with self.assertRaises(PermissionDenied):
            packages.assign(self.owner.user, self.school, term_of(self.term), package_code="standard", pupils=3)
        for code, pupils in (("gold", 3), ("standard", 0), ("standard", "many"), ("standard", 100_001)):
            with self.assertRaises(Rejected):
                self.give(pupils=pupils, code=code)
        given = self.give(pupils=3)
        self.assertEqual(self.give(pupils=5).id, given.id)
        self.assertEqual(PrintSchoolPackage.objects.get().pupils, 5)
        self.approved(self.order())
        with self.assertRaises(Rejected):
            packages.remove(self.staff_user, self.school, given.id)
        with self.assertRaises(PermissionDenied):
            packages.remove(self.owner.user, self.school, given.id)
        with self.assertRaises(Rejected):
            packages.remove(self.staff_user, self.school, "not-an-id")
        unused = self.give(pupils=3, term=AcademicTerm.objects.create(
            session=self.session, code="t3", name="Third Term", sequence=3, starts_on=date(2027, 4, 20),
            ends_on=date(2027, 7, 20)))
        packages.remove(self.staff_user, self.school, unused.id)
        self.assertEqual(PrintSchoolPackage.objects.count(), 1)


class PackagePricingTests(TestCase):
    def setUp(self):
        self.product = PrintProduct.objects.create(code="test_cards", name="Test cards", kind="report_card")
        for low, high, price in ((1, 99, 600), (100, None, 500)):
            PrintPriceBand.objects.create(product=self.product, options_key="", min_quantity=low, max_quantity=high,
                                          unit_price_minor=price * 100, unit_cost_minor=100, setup_minor=2000,
                                          delivery_minor=5000, rush_percent=20, starts_on=date(2027, 1, 1))

    def price(self, quantity, included, rush=False):
        return pricing.price(self.product, "", quantity, rush=rush, included=included, on=date(2027, 1, 10))

    def test_the_band_is_for_the_whole_order_and_setup_only_when_something_is_charged(self):
        found = self.price(150, 100)
        self.assertEqual((found.unit_price_minor, found.charged_quantity), (50000, 50))
        self.assertEqual(found.total_minor, 50 * 50000 + 2000 + 5000)
        free = self.price(150, 150)
        self.assertEqual((free.setup_minor, free.total_minor, free.cost_minor), (0, 5000, 150 * 100))
        self.assertEqual(self.price(10, 500).included_quantity, 10)
        self.assertEqual(self.price(10, -3).included_quantity, 0)

    def test_rush_is_a_share_of_the_whole_printing(self):
        self.assertEqual(self.price(10, 10, rush=True).rush_minor, (10 * 60000 + 2000) * 20 // 100)

    def test_a_placeholder_package_makes_the_price_a_placeholder(self):
        package = PrintPackage.objects.create(code="test_pack", name="Test", placeholder=True)
        PrintPackageItem.objects.create(package=package, product=self.product, per_pupil=1)
        school_package = PrintSchoolPackage(package=package, term_id="t", term_name="T", starts_on=date(2027, 1, 1),
                                            ends_on=date(2027, 3, 1), pupils=5)
        found = pricing.price(self.product, "", 10, rush=False, included=5, package=school_package,
                              on=date(2027, 1, 10))
        self.assertTrue(found.placeholder)
        self.assertFalse(self.price(10, 5).placeholder)
