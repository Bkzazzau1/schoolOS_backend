"""The console's pricing pages: platform operators manage packages and their prices per student (since
2027-01-02), enterprise agreements and discounts here - never a school or organization's own account - and every
change is audited. Reuses apps.billing.pricing's already-tested overlap/validation rules; these
tests cover the console wiring (access, forms, error surfacing), not the rules themselves."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.billing.cycle import run_subscription_cycle
from apps.billing import packages
from apps.billing.models import EnterpriseAgreement, FeaturePackage, PricingAuditEvent, SchoolDiscount
from apps.billing.tests.base import BillingTestCase

User = get_user_model()
PASSWORD = "a-long-test-password-1"


class PricingConsoleAccessTests(TestCase):
    def setUp(self):
        self.ordinary_user = User.objects.create_user("owner@school.ng", PASSWORD)
        self.staff_user = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)

    def test_an_ordinary_account_cannot_reach_the_pricing_page(self):
        self.client.force_login(self.ordinary_user)
        response = self.client.get(reverse("console:pricing"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_platform_staff_can_open_it(self):
        self.client.force_login(self.staff_user)
        response = self.client.get(reverse("console:pricing"))
        self.assertEqual(response.status_code, 200)


class PackageConsoleTests(TestCase):
    """Packages and prices (docs/contracts/feature-packages.md): the migration's three placeholder packages."""

    def setUp(self):
        self.staff_user = User.objects.create_user("ops2@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.staff_user)
        self.basic = FeaturePackage.objects.get(code="basic")

    def post(self, **data):
        return self.client.post(reverse("console:pricing"), data, follow=True)

    def notes(self, response):
        return [str(m) for m in response.context["messages"]]

    def test_the_page_lists_the_three_starting_packages_as_placeholders(self):
        response = self.client.get(reverse("console:pricing"))
        self.assertEqual([row["package"].code for row in response.context["rows"]], ["basic", "standard", "premium"])
        self.assertContains(response, "placeholder: nobody can pay it", count=3)
        self.assertContains(response, "Computer-based tests (CBT)")
        self.assertContains(response, "every school")

    def test_setting_a_price_closes_the_old_one_and_is_audited(self):
        old = packages.current_price(self.basic)
        response = self.post(action="price", package_id=str(self.basic.id), per_student_naira="350",
                             min_students="40", approved="on")
        self.assertIn("new price in effect from now", self.notes(response)[0])
        old.refresh_from_db()
        self.assertIsNotNone(old.effective_until)
        price = packages.current_price(self.basic)
        self.assertEqual((price.per_student_minor, price.min_students, price.approved), (35_000, 40, True))
        self.assertTrue(PricingAuditEvent.objects.filter(action="package_price_set", target_id=str(self.basic.id)).exists())

    def test_a_price_not_ticked_final_stays_a_placeholder(self):
        self.post(action="price", package_id=str(self.basic.id), per_student_naira="350", min_students="50")
        self.assertFalse(packages.current_price(self.basic).approved)

    def test_a_bad_price_is_refused_with_a_message(self):
        before = packages.current_price(self.basic)
        response = self.post(action="price", package_id=str(self.basic.id), per_student_naira="lots", min_students="50")
        self.assertTrue(any("Naira amount" in m for m in self.notes(response)))
        response = self.post(action="price", package_id=str(self.basic.id), per_student_naira="0", min_students="50")
        self.assertTrue(any("more than zero" in m for m in self.notes(response)))
        self.assertEqual(packages.current_price(self.basic).id, before.id)

    def test_ticking_features_saves_only_real_packaged_ones(self):
        standard = FeaturePackage.objects.get(code="standard")
        premium = FeaturePackage.objects.get(code="premium")
        response = self.post(**{
            "action": "features",
            f"features-{self.basic.id}": ["cbt", "report_cards", "class_register", "skulgen_print", "made_up"],
            f"features-{standard.id}": list(standard.features),
            f"features-{premium.id}": list(premium.features),
        })
        self.assertIn("Basic", self.notes(response)[0])
        self.basic.refresh_from_db()
        self.assertEqual(self.basic.features, ["cbt", "report_cards"])  # core, add-on and unknown codes are dropped
        self.assertIn("class_register", packages.package_features(self.basic))  # every school has it anyway
        self.assertTrue(PricingAuditEvent.objects.filter(action="package_features_set").exists())

    def test_a_package_can_be_added_renamed_and_retired(self):
        self.post(action="new", name="Gold")
        gold = FeaturePackage.objects.get(code="gold")
        self.assertEqual(gold.position, 4)
        self.post(action="details", package_id=str(gold.id), name="Gold Plus", summary="All of it.", position="5")
        gold.refresh_from_db()
        self.assertEqual((gold.name, gold.summary, gold.position), ("Gold Plus", "All of it.", 5))
        response = self.post(action="retire", package_id=str(gold.id))
        self.assertIn("can no longer be chosen", self.notes(response)[0])
        gold.refresh_from_db()
        self.assertFalse(gold.is_active)
        self.post(action="restore", package_id=str(gold.id))
        gold.refresh_from_db()
        self.assertTrue(gold.is_active)

    def test_the_brochure_lists_every_feature_and_never_a_placeholder_price(self):
        response = self.client.get(reverse("console:brochure") + "?format=html")
        self.assertEqual(response.status_code, 200)
        from apps.billing import features

        for feature in features.FEATURES:
            self.assertContains(response, feature.name.replace("'", "&#x27;"))
        self.assertContains(response, "Ask us", count=3)
        self.assertNotContains(response, "₦300")
        packages.set_price(self.basic, per_student_minor=30_000, approved=True)
        response = self.client.get(reverse("console:brochure") + "?format=html")
        self.assertContains(response, "₦300")
        self.assertContains(response, "Ask us", count=2)

    def test_the_brochure_is_a_pdf_where_the_server_can_make_one(self):
        from apps.designs import pdf

        response = self.client.get(reverse("console:brochure"))
        if not pdf.available():
            self.assertEqual(response.status_code, 503)
            self.skipTest("This machine cannot make PDFs (WeasyPrint's libraries are missing).")
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_an_ordinary_account_cannot_reach_the_brochure(self):
        self.client.logout()
        self.client.force_login(User.objects.create_user("someone@school.ng", PASSWORD))
        self.assertEqual(self.client.get(reverse("console:brochure")).status_code, 302)


class SchoolEnterpriseAgreementConsoleTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.staff_user = User.objects.create_user("ops3@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.staff_user)

    def _url(self):
        return reverse("console:school_enterprise_agreement", args=[self.school.id])

    def test_shows_no_agreement_yet_for_a_fresh_school(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["agreements"]), [])

    def test_creating_an_agreement_lets_the_school_be_priced_above_every_bracket(self):
        self.client.post(
            self._url(),
            {
                "fixed_fee_naira": "400000",
                "contract_reference": "CONTRACT-2026-014",
                "notes": "Negotiated for 3,500 students",
            },
        )
        agreement = EnterpriseAgreement.objects.get(school=self.school)
        self.assertEqual(agreement.fixed_fee_minor, 40_000_000)
        self.assertEqual(agreement.contract_reference, "CONTRACT-2026-014")
        self.assertEqual(agreement.notes, "Negotiated for 3,500 students")
        # Creating it through this gated, staff-only view is itself the approval.
        self.assertEqual(agreement.approved_by, self.staff_user)
        self.assertIsNotNone(agreement.approved_at)

        from apps.billing.pricing import fixed_fee_for_school
        result = fixed_fee_for_school(self.school, billable_student_count=3_500)
        self.assertEqual((result.fixed_fee_minor, result.source), (40_000_000, "enterprise"))

    def test_an_agreement_is_refused_without_a_contract_reference(self):
        self.client.post(self._url(), {"fixed_fee_naira": "400000", "notes": "Missing contract reference"})
        self.assertFalse(EnterpriseAgreement.objects.filter(school=self.school).exists())


class SchoolDiscountConsoleTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.staff_user = User.objects.create_user("ops-discount@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.staff_user)

    def _url(self):
        return reverse("console:school_discount", args=[self.school.id])

    def test_shows_no_discount_yet_for_a_fresh_school(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["active_discount"])
        self.assertEqual(list(response.context["discounts"]), [])

    def test_creating_a_percent_discount_makes_it_the_active_one(self):
        self.client.post(self._url(), {"action": "create", "kind": "percent", "percent_off": "15", "reason": "renewal deal"})
        discount = SchoolDiscount.objects.get(school=self.school)
        self.assertEqual(discount.kind, "percent")
        self.assertEqual(discount.percent_off, 15)
        self.assertEqual(discount.reason, "renewal deal")
        self.assertEqual(discount.created_by, self.staff_user)

        response = self.client.get(self._url())
        self.assertEqual(response.context["active_discount"].id, discount.id)

    def test_creating_a_fixed_discount_converts_naira_to_kobo(self):
        self.client.post(self._url(), {"action": "create", "kind": "fixed", "amount_off_naira": "20000", "reason": "goodwill credit"})
        discount = SchoolDiscount.objects.get(school=self.school)
        self.assertEqual(discount.kind, "fixed")
        self.assertEqual(discount.amount_off_minor, 2_000_000)

    def test_a_discount_without_a_reason_is_refused(self):
        self.client.post(self._url(), {"action": "create", "kind": "percent", "percent_off": "15", "reason": ""})
        self.assertFalse(SchoolDiscount.objects.filter(school=self.school).exists())

    def test_ending_the_active_discount_removes_it_from_future_pricing(self):
        self.client.post(self._url(), {"action": "create", "kind": "percent", "percent_off": "15", "reason": "deal"})
        discount = SchoolDiscount.objects.get(school=self.school)

        self.client.post(self._url(), {"action": "end", "discount_id": str(discount.id)})
        discount.refresh_from_db()
        self.assertIsNotNone(discount.effective_until)

        response = self.client.get(self._url())
        self.assertIsNone(response.context["active_discount"])

    def test_an_ordinary_account_cannot_reach_the_discount_page(self):
        self.client.logout()
        ordinary = User.objects.create_user("owner-discount-test@school.ng", PASSWORD)
        self.client.force_login(ordinary)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)


class OrganizationDetailShowsBillingHistoryTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.staff_user = User.objects.create_user("ops4@skulgen.com", PASSWORD, is_staff=True)
        self.client.force_login(self.staff_user)

    def test_an_issued_invoices_line_items_and_a_payment_attempt_both_show_on_the_organization_page(self):
        self.set_plan(base_amount_minor=1_000_000)
        self.add_billable_students(self.school, 80)
        run_subscription_cycle(self.subscription.id)
        self.publish_meter()
        cutoff = timezone.now()
        self.subscription.refresh_from_db()
        self.subscription.current_period_start = cutoff - timedelta(hours=1)
        self.subscription.current_period_end = cutoff
        self.subscription.save(update_fields=["current_period_start", "current_period_end"])
        run_subscription_cycle(self.subscription.id)
        invoice = self.subscription.invoices.get()

        from apps.billing.models import PaymentAttempt, PaymentAttemptStatus
        PaymentAttempt.objects.create(invoice=invoice, provider="paystack", reference="sos-console-test", amount_minor=invoice.amount_due_minor, currency=invoice.currency, status=PaymentAttemptStatus.PENDING)

        response = self.client.get(reverse("console:organization_detail", args=[self.organization.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["invoices"]), 1)
        self.assertEqual(response.context["invoices"][0].lines.get().school_id, self.school.id)
        self.assertEqual(len(response.context["payment_attempts"]), 1)
