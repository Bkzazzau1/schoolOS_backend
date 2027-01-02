"""Schools choosing and paying for their own plan: packages priced per student (decided 2027-01-02), the 30-day
free start, paying per term or per year, what locks once the free start is over, and the reminder emails.
What packages hide and refuse is in test_packages.py."""

from datetime import timedelta
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from apps.billing import packages, plan_emails, school_plan
from apps.billing.models import (
    BillingInvoice,
    FeaturePackage,
    InvoiceStatus,
    PaymentAttempt,
    PlanEntitlement,
    SchoolFreeStart,
)
from apps.billing.premium_access import (
    NOT_PAID_MESSAGE,
    PARENT_STORE_ORDERING,
    PREMIUM_CODES,
    REPORT_CARD_GENERATION,
    STAFF_PHONE_CLOCK_IN,
    STUDENT_ID_CARDS,
    require_premium_entitlement,
)
from apps.billing.pricing import create_enterprise_agreement, create_school_discount
from apps.promotions.rewards import give
from apps.schools.models import Membership, Role
from apps.sync.models import SyncRecord

from .base import BillingTestCase, verified_user

PAYSTACK = override_settings(PAYSTACK_SECRET_KEY="sk_test_dummy_secret", PAYSTACK_API_BASE_URL="https://api.paystack.co")
LOCKS_ON = override_settings(PREMIUM_ENFORCEMENT_ENABLED=True)
N = 100  # kobo in a naira


def paystack_checkout():
    """Stands in for Paystack opening a checkout."""
    return patch(
        "apps.billing.providers.PaystackProvider._json_request",
        side_effect=lambda method, path, payload=None: {
            "status": True,
            "data": {"authorization_url": "https://checkout.paystack.com/x1", "access_code": "x1", "reference": payload["reference"]},
        },
    )


#: Per student per term, in naira, as the tests make them final.
PRICES = {"basic": 300, "standard": 500, "premium": 800}


def final_prices():
    for package in FeaturePackage.objects.all():
        packages.set_price(package, per_student_minor=PRICES[package.code] * N, approved=True)


class PlanTestCase(BillingTestCase):
    def setUp(self):
        super().setUp()
        final_prices()
        for code in PREMIUM_CODES:
            self.give_entitlement(code)

    def package(self, code="basic"):
        return FeaturePackage.objects.get(code=code)

    def fee(self, cadence, students, code="basic"):
        return school_plan.fee_for(self.school, cadence, students=students, package=self.package(code))

    def plan(self, who=None):
        return self.get(f"schools/{self.school.id}/plan/", who=who)

    def pay(self, cadence, who=None, package="basic"):
        return self.post(f"schools/{self.school.id}/plan/pay/", {"cadence": cadence, "package": package}, who=who)

    def free_start(self, days):
        SchoolFreeStart.objects.update_or_create(school=self.school, defaults={"ends_at": timezone.now() + timedelta(days=days)})


class PricesTests(PlanTestCase):
    def test_the_starting_packages_are_placeholders_nobody_can_pay(self):
        for package in FeaturePackage.objects.all():
            packages.set_price(package, per_student_minor=PRICES[package.code] * N, approved=False)
        body = self.plan().json()
        self.assertEqual([p["code"] for p in body["packages"]], ["basic", "standard", "premium"])
        self.assertFalse(any(p["approved"] for p in body["packages"]))
        with PAYSTACK, paystack_checkout():
            response = self.pay("term")
        self.assertEqual(response.status_code, 400)
        self.assertIn("not final yet", response.json()["message"])
        self.assertFalse(BillingInvoice.objects.exists())

    def test_the_price_is_per_student_for_at_least_fifty(self):
        for students, naira in ((0, 15_000), (10, 15_000), (50, 15_000), (64, 19_200), (1_000, 300_000),
                                (2_500, 750_000)):
            self.assertEqual(self.fee("term", students).fixed_fee_minor, naira * N, students)
        self.assertEqual(self.fee("term", 64, "premium").fixed_fee_minor, 51_200 * N)

    def test_a_year_is_three_terms_with_ten_percent_off(self):
        year = self.fee("year", 64, "standard")
        self.assertEqual((year.gross_fee_minor, year.fixed_fee_minor, year.discount_minor),
                         (96_000 * N, 86_400 * N, 9_600 * N))

    def test_a_discount_from_skulgen_staff_comes_off(self):
        create_school_discount(school=self.school, kind="percent", percent_off=50, reason="Union member", effective_from=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.fee("term", 10).fixed_fee_minor, 7_500 * N)

    def test_an_enterprise_agreement_is_its_price_whatever_the_package(self):
        create_enterprise_agreement(school=self.school, fixed_fee_minor=90_000 * N, contract_reference="EA-TEST-1",
                                    effective_from=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.fee("term", 3_000, "basic").fixed_fee_minor, 90_000 * N)
        self.assertTrue(self.plan().json()["enterprise"])

    def test_a_new_price_starts_now_and_the_old_one_is_kept(self):
        basic = self.package()
        before = packages.current_price(basic)
        packages.set_price(basic, per_student_minor=350 * N, min_students=40, approved=True)
        before.refresh_from_db()
        self.assertIsNotNone(before.effective_until)
        self.assertEqual(self.fee("term", 0).fixed_fee_minor, 14_000 * N)

    def test_the_owner_sees_every_package_and_every_feature(self):
        self.add_billable_students(self.school, 64)
        body = self.plan().json()
        self.assertEqual(body["students"], 64)
        basic, standard, premium = body["packages"]
        self.assertEqual((basic["perStudentMinor"], basic["minStudents"], basic["chargedStudents"]), (300 * N, 50, 64))
        term, year = basic["options"]
        self.assertEqual((term["cadence"], term["dueMinor"], term["months"]), ("term", 19_200 * N, 4))
        self.assertEqual((year["cadence"], year["dueMinor"], year["savedMinor"], year["months"]),
                         ("year", 51_840 * N, 5_760 * N, 12))
        self.assertIn("cbt", standard["features"])
        self.assertNotIn("cbt", basic["features"])
        self.assertIn("payroll", premium["features"])
        # Every feature SkulGen has, with whether this school has it now: the basics only, as nothing is paid.
        names = {row["code"]: row for row in body["catalog"]}
        self.assertTrue(names["class_register"]["core"] and names["class_register"]["included"])
        self.assertFalse(names["cbt"]["included"])
        self.assertEqual(names["cbt"]["inPackages"], ["standard", "premium"])
        self.assertTrue(names["skulgen_print"]["addOn"])
        self.assertEqual(body["inForce"]["mode"], "basics")
        self.assertEqual(body["options"], basic["options"])  # for an app from before packages
        self.assertFalse(body["quote"])
        self.assertIn("terminals", body["terminalNote"])

    def test_a_retired_package_or_one_without_a_price_is_not_offered(self):
        FeaturePackage.objects.filter(code="premium").update(is_active=False)
        FeaturePackage.objects.create(code="gold", name="Gold", position=9, features=["cbt"])
        self.assertEqual([p["code"] for p in self.plan().json()["packages"]], ["basic", "standard"])
        with PAYSTACK:
            response = self.pay("term", package="premium")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Choose one of the packages", response.json()["message"])

    def test_free_months_from_an_invite_show_on_the_price(self):
        give(self.school, percent_off=100, months=1, source="granted", note="test")
        term = self.plan().json()["packages"][0]["options"][0]
        # No students yet, so 50 at N300, N15,000 a term: one free month is one of its four.
        self.assertEqual(term["rewardsMinor"], 3_750 * N)
        self.assertEqual(term["dueMinor"], 11_250 * N)


class FreeStartTests(PlanTestCase):
    def test_signing_up_gives_a_new_school_thirty_days_free(self):
        response = self.post(
            f"organizations/{self.organization.id}/schools/",
            {"name": "Fresh Start Academy", "schoolType": "primary", "location": "Zaria"},
        )
        self.assertEqual(response.status_code, 201, response.json())
        record = SchoolFreeStart.objects.get(school_id=response.json()["school"]["id"])
        self.assertAlmostEqual((record.ends_at - timezone.now()).total_seconds(), 30 * 86400, delta=120)

    def test_during_the_free_start_everything_is_open_without_paying(self):
        self.free_start(10)
        for code in PREMIUM_CODES:
            require_premium_entitlement(self.school, code=code)  # no refusal
        body = self.plan().json()
        self.assertEqual((body["state"], body["freeStart"]["daysLeft"], body["freeStart"]["active"]), ("free_start", 10, True))

    def test_once_it_is_over_the_paid_features_need_a_plan(self):
        self.free_start(-1)
        for code in PREMIUM_CODES:
            with self.assertRaisesMessage(Exception, NOT_PAID_MESSAGE):
                require_premium_entitlement(self.school, code=code)
        self.assertEqual(self.plan().json()["state"], "unpaid")

    def test_features_show_locked_only_while_skulgen_has_the_locks_on(self):
        self.free_start(-1)
        self.assertFalse(any(f["locked"] for f in self.plan().json()["features"]))
        with LOCKS_ON:
            features = self.plan().json()["features"]
        self.assertEqual([f["code"] for f in features if f["locked"]], list(PREMIUM_CODES))
        self.assertEqual(features[0]["label"], "Wi-Fi clock-in for staff")

    def test_the_review_school_is_never_charged(self):
        self.free_start(365 * 80)
        self.assertEqual(self.plan().json()["state"], "complimentary")

    def test_plans_beginning_gave_every_existing_school_thirty_days_and_the_review_school_forever(self):
        from importlib import import_module

        begin = import_module("apps.billing.migrations.0017_free_starts_and_locked_features").begin
        from apps.organizations.services import create_organization, provision_school

        review_org, _ = create_organization(actor=self.owner, name="Play Review Academy (Google Play review)")
        review, _ = provision_school(actor=self.owner, organization_id=review_org.id, name="Play Review Academy", school_type="primary", location="Lagos")
        PlanEntitlement.objects.filter(code=STUDENT_ID_CARDS).delete()
        begin(django_apps, None)
        ours = SchoolFreeStart.objects.get(school=self.school)
        self.assertAlmostEqual((ours.ends_at - timezone.now()).total_seconds(), 30 * 86400, delta=120)
        self.assertEqual(SchoolFreeStart.objects.get(school=review).ends_at.year, 2099)
        self.assertTrue(PlanEntitlement.objects.filter(plan__code="standard", code=STUDENT_ID_CARDS, enabled=True).exists())


@PAYSTACK
class PayingTests(PlanTestCase):
    def test_paying_per_term_makes_a_four_month_bill_and_opens_paystack(self):
        self.add_billable_students(self.school, 30)
        with paystack_checkout():
            response = self.pay("term")
        self.assertEqual(response.status_code, 201, response.json())
        body = response.json()
        self.assertFalse(body["paid"])
        self.assertEqual(body["payment"]["checkoutUrl"], "https://checkout.paystack.com/x1")
        bill = BillingInvoice.objects.get(id=body["invoice"]["id"])
        self.assertEqual((bill.amount_due_minor, bill.status, bill.metadata["cadence"]), (15_000 * N, InvoiceStatus.OPEN, "term"))
        self.assertEqual((bill.metadata["packageCode"], bill.metadata["perStudentMinor"], bill.metadata["chargedStudents"]),
                         ("basic", 300 * N, 50))
        self.assertEqual(body["invoice"]["packageName"], "Basic")
        self.assertEqual((bill.period_end - bill.period_start).days // 30, 4)
        self.assertEqual(self.plan().json()["pending"]["checkoutUrl"], "https://checkout.paystack.com/x1")

    def test_tapping_pay_twice_uses_the_same_bill(self):
        with paystack_checkout():
            first = self.pay("year").json()
            second = self.pay("year").json()
        self.assertEqual(first["invoice"]["id"], second["invoice"]["id"])
        self.assertEqual(PaymentAttempt.objects.count(), 1)

    def test_a_different_choice_while_a_checkout_is_open_is_refused(self):
        with paystack_checkout():
            self.pay("term")
            response = self.pay("year")
        self.assertEqual(response.status_code, 400)
        self.assertIn("started a few minutes ago", response.json()["message"])

    def test_an_old_unpaid_bill_is_cancelled_and_gives_its_free_months_back(self):
        reward = give(self.school, percent_off=100, months=1, source="granted", note="test")
        with paystack_checkout():
            first = self.pay("term").json()
        reward.refresh_from_db()
        self.assertEqual(reward.months_left, 0)
        PaymentAttempt.objects.update(created_at=timezone.now() - timedelta(hours=2))
        with paystack_checkout():
            second = self.pay("year").json()
        self.assertNotEqual(first["invoice"]["id"], second["invoice"]["id"])
        self.assertEqual(BillingInvoice.objects.get(id=first["invoice"]["id"]).status, InvoiceStatus.VOID)
        reward.refresh_from_db()
        self.assertEqual(reward.months_left, 0)  # given back, then used by the new bill
        self.assertEqual(second["invoice"]["rewards"][0]["months"], 1)

    def test_a_bill_free_months_cover_completely_is_paid_at_once(self):
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        response = self.pay("term")
        self.assertEqual(response.status_code, 201, response.json())
        self.assertTrue(response.json()["paid"])
        self.assertIsNone(response.json()["payment"])
        self.free_start(-1)
        require_premium_entitlement(self.school, code=REPORT_CARD_GENERATION)  # paid for Basic, which has them
        with self.assertRaisesMessage(Exception, "is not in your school's SkulGen package"):
            require_premium_entitlement(self.school, code=STAFF_PHONE_CLOCK_IN)  # a Standard feature
        self.assertEqual(self.plan().json()["state"], "paid")

    def test_paying_again_while_paid_starts_where_the_paid_time_ends(self):
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        first = BillingInvoice.objects.get(id=self.pay("term").json()["invoice"]["id"])
        with paystack_checkout():
            second = BillingInvoice.objects.get(id=self.pay("term").json()["invoice"]["id"])
        self.assertEqual(second.period_start, first.period_end)

    def test_after_paystack_the_owner_checks_and_the_school_is_paid(self):
        self.free_start(-1)
        with paystack_checkout():
            reference = self.pay("term").json()["payment"]["reference"]
        attempt = PaymentAttempt.objects.get(reference=reference)
        verified = {"status": True, "data": {"status": "success", "amount": attempt.amount_minor, "currency": "NGN", "id": 77, "reference": reference}}
        with patch("apps.billing.providers.PaystackProvider._json_request", return_value=verified):
            response = self.post(f"schools/{self.school.id}/plan/check/", {"reference": reference})
        self.assertEqual(response.status_code, 200, response.json())
        self.assertTrue(response.json()["paid"])
        require_premium_entitlement(self.school, code=REPORT_CARD_GENERATION)
        self.assertEqual(self.plan().json()["bills"][0]["status"], "paid")

    def test_choose_term_or_year(self):
        response = self.pay("month")
        self.assertEqual(response.status_code, 400)
        self.assertIn("per term or per year", response.json()["message"])

    def test_an_app_from_before_packages_pays_for_the_package_the_school_has(self):
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        self.pay("term", package="standard")
        with paystack_checkout():
            response = self.post(f"schools/{self.school.id}/plan/pay/", {"cadence": "term"})
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(BillingInvoice.objects.get(id=response.json()["invoice"]["id"]).metadata["packageCode"], "standard")


class WhoCanPayTests(PlanTestCase):
    def test_paying_waits_until_skulgen_can_take_payment_online(self):
        with override_settings(PAYSTACK_SECRET_KEY=""):
            self.assertFalse(self.plan().json()["paymentsAvailable"])
            response = self.pay("term")
        self.assertEqual(response.status_code, 400)
        self.assertIn("not switched on yet", response.json()["message"])
        self.assertFalse(BillingInvoice.objects.exists())

    @PAYSTACK
    def test_a_billing_administrator_can_pay(self):
        with paystack_checkout():
            self.assertEqual(self.pay("term", who=self.billing_administrator()).status_code, 201)

    def test_a_teacher_can_neither_see_nor_pay(self):
        teacher = verified_user("teacher@example.ng")
        Membership.objects.create(user=teacher, school=self.school, role=Role.TEACHER)
        self.assertEqual(self.plan(who=teacher).status_code, 403)
        self.assertEqual(self.pay("term", who=teacher).status_code, 403)


@LOCKS_ON
class LockedFeaturesTests(PlanTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = verified_user("clock@example.ng")
        self.membership = Membership.objects.create(user=self.teacher, school=self.school, role=Role.TEACHER)

    def clock_in(self):
        self.client.force_authenticate(self.teacher)
        today = timezone.now().date().isoformat()
        stamp = timezone.now().isoformat()
        return self.client.post("/api/v1/sync/push/", {
            "id": f"m-{today}", "tenantId": str(self.school.id), "membershipId": str(self.membership.id),
            "entityType": "staff_clock_day", "entityId": f"{self.membership.id}_{today}", "operation": "create",
            "payload": {"date": today, "inAt": stamp, "inVerifiedBy": "biometric"},
        }, format="json")

    def test_clocking_in_from_a_phone_is_open_during_the_free_start(self):
        self.free_start(5)
        response = self.clock_in()
        self.assertEqual(response.status_code, 200, response.json())
        self.assertTrue(SyncRecord.objects.filter(entity_type="staff_clock_day").exists())

    def test_clocking_in_from_a_phone_needs_a_plan_after_it(self):
        self.free_start(-1)
        response = self.clock_in()
        self.assertEqual(response.json()["message"], NOT_PAID_MESSAGE)
        self.assertFalse(SyncRecord.objects.filter(entity_type="staff_clock_day").exists())

    def test_parents_cannot_order_in_the_app_after_it_but_the_school_is_told_why(self):
        from apps.schoolstore.orders import closed_reason, settings_for

        store = settings_for(self.school)
        store.parents_can_order = True
        store.save()
        self.free_start(5)
        self.assertNotIn("SkulGen plan", closed_reason(self.school))
        self.free_start(-1)
        self.assertIn("renews its SkulGen plan", closed_reason(self.school))

    def test_the_parent_store_and_id_cards_are_reported_to_the_app(self):
        self.free_start(-1)
        entitlements = self.get(f"schools/{self.school.id}/billing/entitlements/").json()["entitlements"]
        for code in (PARENT_STORE_ORDERING, STUDENT_ID_CARDS):
            self.assertFalse(entitlements[code]["available"])
            self.assertEqual(entitlements[code]["reason"], NOT_PAID_MESSAGE)


@LOCKS_ON
@PAYSTACK
class ReminderTests(PlanTestCase):
    def test_a_week_before_and_the_day_before_once_each(self):
        self.free_start(6)
        self.assertEqual(plan_emails.send_due_reminders(), {"week": 1, "day": 0})
        self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 0})
        self.assertIn("7 days left", mail.outbox[0].subject)
        self.assertIn("Class attendance register", mail.outbox[0].body)
        self.assertIn("Basic: ₦15,000 per term", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ["owner@example.ng"])
        SchoolFreeStart.objects.filter(school=self.school).update(ends_at=timezone.now() + timedelta(hours=20))
        self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 1})
        self.assertIn("ends tomorrow", mail.outbox[1].subject)
        self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 0})

    def test_nothing_is_sent_to_a_school_that_has_paid(self):
        self.free_start(6)
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        self.pay("term")
        self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 0})

    def test_nothing_is_sent_while_the_locks_are_off_or_payment_is_not_possible(self):
        self.free_start(6)
        with override_settings(PREMIUM_ENFORCEMENT_ENABLED=False):
            self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 0})
        with override_settings(PAYSTACK_SECRET_KEY=""):
            self.assertEqual(plan_emails.send_due_reminders(), {"week": 0, "day": 0})
        self.assertEqual(len(mail.outbox), 0)
