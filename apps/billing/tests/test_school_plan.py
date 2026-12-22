"""Schools choosing and paying for their own plan (approved 2026-12-22): the approved prices, the
30-day free start, paying per term or per year, what locks once the free start is over, and the
reminder emails."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.billing import plan_emails, school_plan
from apps.billing.models import (
    BillingInvoice,
    InvoiceStatus,
    PaymentAttempt,
    PlanEntitlement,
    PricingBracket,
    SchoolFreeStart,
)
from apps.billing.premium_access import (
    NOT_PAID_MESSAGE,
    PARENT_STORE_ORDERING,
    PREMIUM_CODES,
    STAFF_PHONE_CLOCK_IN,
    STUDENT_ID_CARDS,
    require_premium_entitlement,
)
from apps.billing.pricing import create_school_discount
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


class PlanTestCase(BillingTestCase):
    def setUp(self):
        super().setUp()
        call_command("set_plan_prices", "--apply", stdout=StringIO())
        for code in PREMIUM_CODES:
            self.give_entitlement(code)

    def plan(self, who=None):
        return self.get(f"schools/{self.school.id}/plan/", who=who)

    def pay(self, cadence, who=None):
        return self.post(f"schools/{self.school.id}/plan/pay/", {"cadence": cadence}, who=who)

    def free_start(self, days):
        SchoolFreeStart.objects.update_or_create(school=self.school, defaults={"ends_at": timezone.now() + timedelta(days=days)})


class PricesTests(PlanTestCase):
    def test_the_approved_prices_are_in_effect_and_setting_them_again_changes_nothing(self):
        steps = [(r["minStudents"], r["maxStudents"], r["termMinor"]) for r in school_plan.price_table()]
        self.assertEqual(steps, [
            (1, 50, 20_000 * N), (51, 100, 40_000 * N), (101, 200, 60_000 * N), (201, 300, 75_000 * N),
            (301, 600, 120_000 * N), (601, 1_000, 180_000 * N), (1_001, 2_000, 250_000 * N),
        ])
        before = PricingBracket.objects.count()
        out = StringIO()
        call_command("set_plan_prices", "--apply", stdout=out)
        self.assertIn("already in effect", out.getvalue())
        self.assertEqual(PricingBracket.objects.count(), before)

    def test_without_apply_nothing_changes(self):
        PricingBracket.objects.filter(min_students=1, max_students=50).update(fixed_fee_minor=1)
        out = StringIO()
        call_command("set_plan_prices", stdout=out)
        self.assertIn("Nothing changed", out.getvalue())
        self.assertTrue(PricingBracket.objects.filter(min_students=1, max_students=50, fixed_fee_minor=1).exists())

    def test_a_school_with_no_students_pays_the_smallest_price(self):
        self.assertEqual(school_plan.fee_for(self.school, "term", students=0).fixed_fee_minor, 20_000 * N)

    def test_a_year_is_three_terms_with_ten_percent_off(self):
        year = school_plan.fee_for(self.school, "year", students=64)
        self.assertEqual((year.gross_fee_minor, year.fixed_fee_minor, year.discount_minor), (120_000 * N, 108_000 * N, 12_000 * N))

    def test_the_price_follows_the_number_of_students(self):
        for students, naira in ((50, 20_000), (51, 40_000), (150, 60_000), (201, 75_000), (2_000, 250_000)):
            self.assertEqual(school_plan.fee_for(self.school, "term", students=students).fixed_fee_minor, naira * N, students)

    def test_a_discount_from_skulgen_staff_comes_off(self):
        create_school_discount(school=self.school, kind="percent", percent_off=50, reason="Union member", effective_from=timezone.now() - timedelta(minutes=1))
        self.assertEqual(school_plan.fee_for(self.school, "term", students=10).fixed_fee_minor, 10_000 * N)

    def test_the_owner_sees_their_price_options_and_the_whole_table(self):
        self.add_billable_students(self.school, 64)
        body = self.plan().json()
        self.assertEqual(body["students"], 64)
        self.assertEqual(body["bracket"], {"minStudents": 51, "maxStudents": 100})
        term, year = body["options"]
        self.assertEqual((term["cadence"], term["dueMinor"], term["months"]), ("term", 40_000 * N, 4))
        self.assertEqual((year["cadence"], year["dueMinor"], year["savedMinor"], year["months"]), ("year", 108_000 * N, 12_000 * N, 12))
        self.assertEqual(len(body["prices"]), 7)
        self.assertFalse(body["quote"])
        self.assertIn("terminals", body["terminalNote"])

    def test_above_the_largest_step_the_school_is_quoted(self):
        with patch("apps.billing.school_plan.student_count", return_value=2_500):
            body = self.plan().json()
            self.assertTrue(body["quote"])
            self.assertEqual(body["options"], [])
            with PAYSTACK:
                response = self.pay("term")
        self.assertEqual(response.status_code, 400)
        self.assertIn("quote", response.json()["message"])

    def test_free_months_from_an_invite_show_on_the_price(self):
        give(self.school, percent_off=100, months=1, source="granted", note="test")
        term = self.plan().json()["options"][0]
        # No students yet, so the smallest price, N20,000 a term: one free month is one of its four.
        self.assertEqual(term["rewardsMinor"], 5_000 * N)
        self.assertEqual(term["dueMinor"], 15_000 * N)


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
        self.assertEqual((bill.amount_due_minor, bill.status, bill.metadata["cadence"]), (20_000 * N, InvoiceStatus.OPEN, "term"))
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
        require_premium_entitlement(self.school, code=STAFF_PHONE_CLOCK_IN)  # paid: open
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
        require_premium_entitlement(self.school, code=STAFF_PHONE_CLOCK_IN)
        self.assertEqual(self.plan().json()["bills"][0]["status"], "paid")

    def test_choose_term_or_year(self):
        response = self.pay("month")
        self.assertEqual(response.status_code, 400)
        self.assertIn("per term or per year", response.json()["message"])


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
        self.assertIn("Wi-Fi clock-in for staff", mail.outbox[0].body)
        self.assertIn("per term", mail.outbox[0].body)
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
