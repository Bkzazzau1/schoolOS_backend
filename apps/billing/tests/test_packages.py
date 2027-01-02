"""What a school's package hides and refuses (docs/contracts/feature-packages.md), moving up part-way through paid
time, the feature list itself, and the public offer the website reads."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.access import catalog as access_catalog
from apps.access.services import effective_activities
from apps.billing import features, packages, school_plan
from apps.billing.models import BillingInvoice, FeaturePackage, InvoiceStatus, SchoolFreeStart
from apps.billing.premium_access import PREMIUM_CODES
from apps.promotions.rewards import give
from apps.schools.models import Membership, Role
from apps.sync.access_tiers import ACADEMIC_CONTINUITY_ENTITY_TYPES, ESSENTIAL_ENTITY_TYPES
from apps.sync.models import SyncRecord

from .base import verified_user
from .test_school_plan import LOCKS_ON, N, PAYSTACK, PlanTestCase, paystack_checkout


class FeatureListTests(TestCase):
    def test_every_screen_named_exists_and_belongs_to_one_feature(self):
        for feature in features.FEATURES:
            for key in feature.activities:
                self.assertIn(key, access_catalog.ACTIVITIES, f"{feature.code}: {key}")

    def test_the_locks_are_the_five_premium_codes(self):
        self.assertEqual(sorted(features._BY_LOCK), sorted(PREMIUM_CODES))

    def test_nothing_every_school_keeps_working_can_be_refused(self):
        packaged = {e for e, f in features._BY_ENTITY.items() if not f.core}
        self.assertFalse(packaged & (ESSENTIAL_ENTITY_TYPES | ACADEMIC_CONTINUITY_ENTITY_TYPES))

    def test_no_landing_screen_is_in_a_package(self):
        for role in Role.values:
            for key in access_catalog.essential_keys(role):
                feature = features.feature_for_activity(key)
                self.assertTrue(feature is None or feature.core or feature.add_on, key)

    def test_the_website_page_lists_every_feature_as_the_command_writes_it(self):
        from apps.billing.management.commands.write_features_page import PAGE, render

        page = PAGE.read_text(encoding="utf-8")
        self.assertEqual(page, render(), "website/features/ is out of date: run python manage.py write_features_page")
        for feature in features.FEATURES:
            self.assertIn(f'data-code="{feature.code}"', page)

    def test_the_starting_packages_only_name_features_that_exist(self):
        for package in FeaturePackage.objects.all():
            self.assertLessEqual(set(package.features), features.sellable_codes(), package.code)
        premium = FeaturePackage.objects.get(code="premium")
        self.assertEqual(set(premium.features), features.sellable_codes())


class HidingTests(PlanTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = verified_user("teach@example.ng")
        self.membership = Membership.objects.create(user=self.teacher, school=self.school, role=Role.TEACHER)
        SchoolFreeStart.objects.update_or_create(school=self.school, defaults={"ends_at": timezone.now() - timedelta(days=1)})

    def screens(self, membership=None):
        membership = Membership.objects.select_related("school").get(pk=(membership or self.membership).pk)
        return effective_activities(membership)

    def paid_for(self, code):
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        response = self.pay("term", package=code)
        self.assertTrue(response.json()["paid"], response.json())

    def push(self, entity_type, payload, entity_id="x-1"):
        self.client.force_authenticate(self.teacher)
        return self.client.post("/api/v1/sync/push/", {
            "id": f"m-{entity_type}-{entity_id}", "tenantId": str(self.school.id),
            "membershipId": str(self.membership.id), "entityType": entity_type, "entityId": entity_id,
            "operation": "create", "payload": payload,
        }, format="json")

    def test_while_the_locks_are_off_nothing_is_hidden(self):
        self.assertIn("teacher.cbt", self.screens())
        self.assertEqual(packages.hidden_activities(self.school), set())

    @LOCKS_ON
    def test_unpaid_after_the_free_start_only_the_basics_show(self):
        screens = self.screens()
        self.assertIn("teacher.class-register", screens)   # every school keeps its register
        self.assertIn("teacher.assessments", screens)      # and entering scores
        self.assertIn("teacher.dashboard", screens)        # and its landing screen
        self.assertNotIn("teacher.cbt", screens)
        self.assertNotIn("teacher.lesson-plans", screens)
        owner = self.screens(self.proprietor_membership)
        self.assertIn("owner.subscriptions", owner)
        self.assertNotIn("owner.payroll", owner)
        self.assertIn("owner.printing", owner)  # ordered from SkulGen, never part of a package

    @LOCKS_ON
    def test_during_the_free_start_everything_shows(self):
        SchoolFreeStart.objects.filter(school=self.school).update(ends_at=timezone.now() + timedelta(days=3))
        self.assertIn("teacher.cbt", self.screens())
        self.assertIn("owner.payroll", self.screens(self.proprietor_membership))

    @LOCKS_ON
    @PAYSTACK
    def test_a_paid_package_shows_its_own_features(self):
        self.paid_for("basic")
        screens = self.screens()
        self.assertIn("teacher.class-teacher", screens)   # report cards are in Basic
        self.assertIn("teacher.timetable", screens)
        self.assertNotIn("teacher.cbt", screens)          # CBT is in Standard
        self.assertEqual(self.plan().json()["inForce"], {
            "mode": "package", "reason": "paid", "packageCode": "basic", "packageName": "Basic"})

    @LOCKS_ON
    @PAYSTACK
    def test_new_work_outside_the_package_is_refused_but_basics_are_not(self):
        self.paid_for("basic")
        today = timezone.localdate().isoformat()
        refused = self.push("teacher_weekly_learning_update", {"summary": "We did fractions.", "weekOf": today})
        self.assertEqual((refused.status_code, refused.json()["disposition"]), (422, "rejected"))
        self.assertEqual(refused.json()["message"], "Weekly learning notes is not in your school's SkulGen package.")
        self.assertFalse(SyncRecord.objects.filter(entity_type="teacher_weekly_learning_update").exists())
        school = type(self.school).objects.get(pk=self.school.pk)
        for kept in ("class_day_register", "student_registration", "academic_assessment", "school_event",
                     "academic_report_card_batch", "academic_cbt_attempt"):
            self.assertIsNone(packages.refusal_for_change(school, kept), kept)  # report cards are in Basic
        # A CBT draft and a pupil's homework are never refused: only publishing a test (its lock) and setting homework are.
        self.assertIsNone(packages.refusal_for_change(school, "academic_cbt_test"))
        self.assertIsNone(packages.refusal_for_change(school, "student_assignment_submission"))
        self.assertIsNotNone(packages.refusal_for_change(school, "academic_assignment"))

    @LOCKS_ON
    @PAYSTACK
    def test_money_tools_outside_the_package_start_nothing_new_but_stay_open_to_look_at(self):
        self.paid_for("basic")
        base = f"schools/{self.school.id}/"
        for tail, name in (
            ("collections/batches/", "Smart Money Collection"),
            ("mandates/debit-batches/", "Direct debit mandates"),
            ("transferverify/network/requests/", "TransferVerify"),
        ):
            refused = self.post(base + tail, {"title": "Term 2"})
            self.assertEqual(refused.status_code, 403, tail)
            self.assertEqual(refused.json()["detail"], f"{name} is not in your school's SkulGen package.")
        self.assertEqual(self.get(base + "collections/batches/").status_code, 200)
        self.assertEqual(self.get(base + "mandates/debit-batches/").status_code, 200)
        self.assertEqual(self.get(base + "transferverify/network/requests/sent/").status_code, 200)

    @PAYSTACK
    def test_the_money_tools_refuse_nothing_while_the_locks_are_off(self):
        self.paid_for("basic")
        packages.require_feature(self.school, "smart_collection")  # no refusal
        response = self.post(f"schools/{self.school.id}/transferverify/network/requests/", {})
        self.assertNotEqual(response.status_code, 403)

    @LOCKS_ON
    @PAYSTACK
    def test_premium_includes_the_money_tools(self):
        self.paid_for("premium")
        school = type(self.school).objects.get(pk=self.school.pk)
        for code in ("smart_collection", "mandates", "transferverify"):
            packages.require_feature(school, code)  # no refusal

    @LOCKS_ON
    def test_a_school_outside_skulgen_billing_keeps_everything(self):
        self.school.organization_id = None  # in memory only: a school from before SkulGen accounts
        self.assertEqual(packages.in_force(self.school).mode, "everything")


@PAYSTACK
class MovingUpTests(PlanTestCase):
    def setUp(self):
        super().setUp()
        SchoolFreeStart.objects.update_or_create(school=self.school, defaults={"ends_at": timezone.now() - timedelta(days=1)})

    def test_moving_up_starts_now_and_costs_the_difference_for_the_time_left(self):
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        basic_bill = BillingInvoice.objects.get(id=self.pay("term", package="basic").json()["invoice"]["id"])
        standard = self.plan().json()["packages"][1]
        up = standard["options"][0]
        self.assertEqual(up["cadence"], "upgrade")
        self.assertEqual(up["label"], "Move up from Basic now")
        # 50 students: Basic N15,000 a term, Standard N25,000: N10,000 for a whole term, a little less as days pass.
        self.assertLessEqual(up["dueMinor"], 10_000 * N)
        self.assertGreater(up["dueMinor"], 9_500 * N)
        with paystack_checkout():
            response = self.pay("upgrade", package="standard")
        self.assertEqual(response.status_code, 201, response.json())
        bill = BillingInvoice.objects.get(id=response.json()["invoice"]["id"])
        self.assertEqual((bill.amount_due_minor, bill.metadata["packageCode"]), (up["dueMinor"], "standard"))
        self.assertEqual(bill.period_end, basic_bill.period_end)
        self.assertLess(bill.period_start - timezone.now(), timedelta(minutes=1))
        # Once paid, Standard is what the school has, until the end of the time it had paid for.
        BillingInvoice.objects.filter(pk=bill.pk).update(status=InvoiceStatus.PAID, amount_paid_minor=bill.amount_due_minor)
        self.assertEqual(packages.in_force(self.school).package.code, "standard")

    def test_there_is_no_moving_up_without_paid_time_or_to_a_smaller_package(self):
        self.assertEqual([o["cadence"] for o in self.plan().json()["packages"][1]["options"]], ["term", "year"])
        response = self.pay("upgrade", package="standard")
        self.assertEqual(response.status_code, 400)
        self.assertIn("no paid time to move up for", response.json()["message"])
        give(self.school, percent_off=100, months=4, source="granted", note="test")
        self.pay("term", package="standard")
        basic = self.plan().json()["packages"][0]
        self.assertEqual([o["cadence"] for o in basic["options"]], ["term", "year"])  # Basic starts when Standard ends

    def test_a_year_paid_for_moves_up_at_the_yearly_price(self):
        give(self.school, percent_off=100, months=12, source="granted", note="test")
        self.pay("year", package="basic")
        up = school_plan.upgrade_difference(self.school, FeaturePackage.objects.get(code="premium"), students=0)
        # 50 students: N40,000 - N15,000 = N25,000 a term, less 10% for paying by the year, for about 3 terms.
        self.assertLessEqual(up["amountMinor"], 3 * 22_500 * N)
        self.assertGreater(up["amountMinor"], int(2.9 * 22_500 * N))


class PublicOfferTests(PlanTestCase):
    def test_the_website_reads_every_feature_and_only_final_prices(self):
        packages.set_price(FeaturePackage.objects.get(code="premium"), per_student_minor=800 * N, approved=False)
        self.client.force_authenticate(None)
        response = self.client.get("/api/v1/public/packages/", HTTP_ORIGIN="https://skulgen.com")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Access-Control-Allow-Origin"], "https://skulgen.com")
        body = response.json()
        self.assertEqual(len(body["features"]), len(features.FEATURES))
        prices = {p["code"]: p["perStudentMinor"] for p in body["packages"]}
        self.assertEqual(prices, {"basic": 300 * N, "standard": 500 * N, "premium": None})
        self.assertNotIn("schoolId", str(body))

    def test_another_website_is_not_told_it_may_read_it(self):
        response = self.client.get("/api/v1/public/packages/", HTTP_ORIGIN="https://example.com")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.has_header("Access-Control-Allow-Origin"))
