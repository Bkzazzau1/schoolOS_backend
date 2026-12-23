"""Campus isolation for the school's money (apps/owner/jobs/campus.py). A family belongs to a campus when one of its
children is on it; someone the owner limited to one campus sees that campus's families, charges, payments and store
accounts, changes only their own campus's pupils' charges, and never touches what covers the whole school: fee
schedules, the store's settings, Smart Money Collection or Mandates. Everyone else keeps the whole school."""

from apps.bankconnect.constants import DUTY_RECONCILE
from apps.concessions.constants import CONCESSION
from apps.financeledger.constants import PAYMENT, REMINDER
from apps.schoolstore.constants import STORE_ITEM, STORE_SALE
from apps.smartcollect.tests.base import CollectTestCase
from apps.sync import registry
from apps.sync.models import SyncRecord
from apps.transferverify.services import CLASSIFY_DUTY
from apps.transferverify.visibility import bad_debt_classification_visible_payload

from ..models import StudentReceivable
from .. import families

NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"


class CampusMoneyTests(CollectTestCase):
    def setUp(self):
        super().setUp()
        for campus_id, name in ((NORTH, "North"), (SOUTH, "South")):
            SyncRecord.objects.create(school=self.school, entity_type="campus", entity_id=campus_id,
                                      payload={"id": campus_id, "name": name})
        self.jss.campus_id, self.primary.campus_id = NORTH, SOUTH
        self.jss.save(update_fields=["campus_id"])
        self.primary.save(update_fields=["campus_id"])
        self.musa = self.make_family("Musa", klass=self.jss)  # North
        self.okafor = self.make_family("Okafor", klass=self.primary)  # South
        # The Yusuf family has a child on each campus.
        self.yusuf_north = self.make_student("Hauwa", "Yusuf", guardian="Yusuf Parent", phone="08037770001")
        self.yusuf_south = self.make_student("Bala", "Yusuf", guardian="Yusuf Parent", phone="08037770001")
        self.enroll(self.yusuf_north, self.jss, self.session)
        self.enroll(self.yusuf_south, self.primary, self.session)
        self.yusuf = families.create_family(self.school, display_name="Yusuf family", actor=self.owner,
                                            students=[self.yusuf_north, self.yusuf_south])
        self.charge_family(self.yusuf, [self.yusuf_north, self.yusuf_south], 50_000, term=self.term1)

        self.finance = self.members["accountant"]
        self.limit(self.finance, NORTH)

    # -- helpers --------------------------------------------------------------------------------------

    def limit(self, member, campus_id, status="active"):
        SyncRecord.objects.update_or_create(
            school=self.school, entity_type="owner_job_assignment", entity_id=f"JOB-CAMPUS-{member.id}",
            defaults={"payload": {"membershipId": str(member.id), "duties": [], "status": status, "campusId": campus_id}},
        )

    def call(self, method, path, who, data=None):
        self.client.force_authenticate(who.user)
        return getattr(self.client, method)(f"/api/v1/schools/{self.school.id}/{path}", data or {}, format="json")

    def kid(self, family):
        return families.active_students(family).first()

    def charge_of(self, student):
        return StudentReceivable.objects.filter(student=student).first()

    def assertRefused(self, response, code):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["code"], code)

    # -- fees -----------------------------------------------------------------------------------------

    def test_families_charges_and_reports_follow_the_children(self):
        listed = self.call("get", "receivables/families/?limit=50", self.finance)
        self.assertEqual(listed.status_code, 200, listed.json())
        self.assertEqual({f["id"] for f in listed.json()["families"]}, {str(self.musa.id), str(self.yusuf.id)})
        everyone = self.call("get", "receivables/families/?limit=50", self.owner).json()["families"]
        self.assertEqual({f["id"] for f in everyone}, {str(self.musa.id), str(self.yusuf.id), str(self.okafor.id)})

        self.assertEqual(self.call("get", f"receivables/families/{self.okafor.id}/", self.finance).status_code, 404)
        self.assertEqual(self.call("get", f"receivables/families/{self.yusuf.id}/", self.finance).status_code, 200)

        charges = self.call("get", "receivables/charges/?limit=200", self.finance).json()
        expected = StudentReceivable.objects.filter(family__in=[self.musa, self.yusuf]).count()
        self.assertEqual(charges["total"], expected)
        self.assertLess(charges["total"], self.call("get", "receivables/charges/?limit=200", self.owner).json()["total"])
        self.assertEqual(self.call("get", f"receivables/charges/{self.charge_of(self.kid(self.okafor)).id}/", self.finance).status_code, 404)

        mine = self.call("get", "receivables/reports/position/", self.finance)
        self.assertEqual(mine.status_code, 200, mine.json())
        self.assertNotEqual(mine.json()["position"], self.call("get", "receivables/reports/position/", self.owner).json()["position"])

    def test_a_campus_billing_authority_changes_only_their_own_pupils_charges_and_never_fee_schedules(self):
        principal = self.members["principal"]
        self.give_duty(principal)
        self.limit(principal, NORTH)
        adjust = {"kind": "discount", "amountMinor": 100, "reason": "Scholarship"}

        okafor_charge = self.charge_of(self.kid(self.okafor))
        self.assertEqual(self.call("post", f"receivables/charges/{okafor_charge.id}/adjust/", principal, adjust).status_code, 404)
        sibling_charge = self.charge_of(self.yusuf_south)
        self.assertRefused(self.call("post", f"receivables/charges/{sibling_charge.id}/adjust/", principal, adjust),
                           "student_not_on_campus")
        musa_charge = self.charge_of(self.kid(self.musa))
        self.assertEqual(self.call("post", f"receivables/charges/{musa_charge.id}/adjust/", principal, adjust).status_code, 201)

        self.assertRefused(self.call("post", "receivables/fee-schedules/", principal,
                                     {"sessionId": str(self.session.id), "name": "Extra"}), "whole_school_only")
        self.assertRefused(self.call("get", "receivables/families/bridge/", principal), "whole_school_only")
        self.assertRefused(self.call("post", "receivables/families/", principal, {"displayName": "Empty family"}),
                           "students_required")

    # -- bank payments --------------------------------------------------------------------------------

    def test_bank_payments_are_those_of_the_campus_families_and_the_unmatched(self):
        unmatched = self.payment(10_000)
        theirs = self.payment(20_000)
        theirs.family = self.okafor
        theirs.save(update_fields=["family"])
        self.give_duty(self.finance, DUTY_RECONCILE)

        mine = self.call("get", "collections/transactions/?limit=200", self.finance)
        self.assertEqual(mine.status_code, 200, mine.json())
        seen = {t["id"] for t in mine.json()["transactions"]}
        self.assertIn(str(unmatched.id), seen)
        self.assertNotIn(str(theirs.id), seen)
        self.assertIn(str(theirs.id), {t["id"] for t in self.call("get", "collections/transactions/?limit=200", self.owner).json()["transactions"]})

        self.assertEqual(self.call("post", f"collections/transactions/{theirs.id}/decide/", self.finance,
                                   {"action": "ignore"}).status_code, 404)
        refused = self.call("post", f"collections/transactions/{unmatched.id}/decide/", self.finance,
                            {"action": "match", "studentId": str(self.kid(self.okafor).id)})
        self.assertRefused(refused, "student_not_on_campus")

        found = self.call("get", "collections/students/?q=Okafor", self.finance)
        self.assertEqual(found.status_code, 200, found.json())
        self.assertEqual(found.json()["students"], [])
        self.assertNotEqual(self.call("get", "collections/students/?q=Okafor", self.owner).json()["students"], [])

    def test_smart_money_collection_and_mandates_are_for_the_whole_school_only(self):
        for path in ("collections/dashboard/", "mandates/overview/"):
            self.assertEqual(self.call("get", path, self.finance).status_code, 403, path)
            self.assertEqual(self.call("get", path, self.owner).status_code, 200, path)
        self.limit(self.finance, NORTH, status="revoked")
        for path in ("collections/dashboard/", "mandates/overview/"):
            self.assertEqual(self.call("get", path, self.finance).status_code, 200, path)

    # -- the store ------------------------------------------------------------------------------------

    def test_the_store_sells_to_and_shows_only_the_campus_families(self):
        self.push(STORE_ITEM, "ITEM-1", {"id": "ITEM-1", "name": "Textbook", "price": 5_000, "stock": 10})

        def sell(sale_id, student, who):
            return self.push(STORE_SALE, sale_id, {
                "id": sale_id, "studentId": student.student_code, "studentName": student.full_name, "className": "JSS 1",
                "items": [{"itemId": "ITEM-1", "quantity": 1}], "method": "Family account", "reference": "", "note": "",
            }, who=who)

        self.ok(sell("SALE-1", self.kid(self.musa), self.owner))
        self.ok(sell("SALE-2", self.kid(self.okafor), self.owner))
        self.rejected(sell("SALE-3", self.kid(self.okafor), self.finance), "one campus")
        self.ok(sell("SALE-4", self.kid(self.musa), self.finance))

        listed = self.call("get", "store/families/", self.finance)
        self.assertEqual(listed.status_code, 200, listed.json())
        self.assertEqual({f["family"]["id"] for f in listed.json()["families"]}, {str(self.musa.id)})
        everyone = self.call("get", "store/families/", self.owner).json()["families"]
        self.assertEqual({f["family"]["id"] for f in everyone}, {str(self.musa.id), str(self.okafor.id)})
        self.assertEqual(self.call("get", f"store/families/{self.okafor.id}/", self.finance).status_code, 404)

        refused = self.call("put", "store/settings/", self.finance, {"parentsCanOrder": True})
        self.assertRefused(refused, "whole_school_only")

        sales = registry.get(STORE_SALE)
        finance = self.fresh(self.finance)
        self.assertIsNone(sales.visible(finance, {"studentId": self.kid(self.okafor).student_code}))
        self.assertIsNotNone(sales.visible(finance, {"studentId": self.kid(self.musa).student_code}))

    # -- the Finance Office's own records -------------------------------------------------------------

    def test_receipts_reminders_concessions_and_bad_debts_follow_the_pupil(self):
        okafor_kid, musa_kid = self.kid(self.okafor), self.kid(self.musa)

        def receipt(payment_id, student):
            return self.push(PAYMENT, payment_id, {
                "id": payment_id, "studentId": student.student_code, "studentName": student.full_name,
                "className": "JSS 1", "term": "First Term", "amount": 5_000, "method": "Cash",
            }, who=self.finance)

        self.rejected(receipt("PAY-1", okafor_kid), "one campus")
        self.ok(receipt("PAY-2", musa_kid))
        finance = self.fresh(self.finance)
        payments = registry.get(PAYMENT)
        self.assertIsNone(payments.visible(finance, {"studentId": okafor_kid.student_code}))
        self.assertIsNotNone(payments.visible(finance, {"studentId": musa_kid.student_code}))
        self.assertIsNotNone(payments.visible(finance, {"studentId": "UNKNOWN", "className": "JSS 1"}))

        reminders = registry.get(REMINDER)
        self.assertIsNone(reminders.visible(finance, {"studentId": okafor_kid.student_code}))
        self.assertIsNone(reminders.visible(finance, {"studentId": "UNKNOWN"}))
        self.assertIsNotNone(reminders.visible(finance, {"studentId": musa_kid.student_code}))
        self.assertIsNotNone(reminders.visible(self.fresh(self.owner), {"studentId": okafor_kid.student_code}))

        principal = self.members["principal"]
        self.give_duty(principal)
        self.limit(principal, NORTH)
        concessions = registry.get(CONCESSION)
        principal = self.fresh(principal)
        self.assertIsNone(concessions.visible(principal, {"className": "Primary 3", "requestedByMembershipId": "someone"}))
        self.assertIsNotNone(concessions.visible(principal, {"className": "JSS 1", "requestedByMembershipId": "someone"}))

        self.give_duty(self.finance, CLASSIFY_DUTY)
        finance = self.fresh(self.finance)
        self.assertIsNone(bad_debt_classification_visible_payload(finance, {"studentId": str(okafor_kid.id)}))
        self.assertIsNotNone(bad_debt_classification_visible_payload(finance, {"studentId": str(musa_kid.id)}))

    def fresh(self, member):
        from apps.schools.models import Membership

        return Membership.objects.select_related("school", "user").get(id=member.id)
