"""Selling from the school store ON THE FAMILY'S ACCOUNT. The child takes the item now; the family pays later into its own STORE account
number, which is never its school-fees account. Money paid into one never pays the other's charges - overpayments included."""

from unittest import mock

from apps.bankconnect import review, sandbox_tools
from apps.bankconnect.provider_connections import BankRejected
from apps.bankconnect.models import BankTransaction, TransactionAllocation
from apps.bankconnect.providers.base import ProvisionedAccount, ProviderRejected
from apps.bankconnect.providers.sandbox import SandboxConnector, inject_fault
from apps.receivables import collection_accounts, families, ledger as fee_ledger, merging, statements
from apps.receivables.models import AccountPurpose, AccountStatus
from apps.smartcollect.tests.base import N, CollectTestCase

from .. import accounts, ledger
from ..constants import STORE_ITEM, STORE_SALE
from ..models import ChargeStatus, RequestStatus, StoreAccountRequest, StoreCharge

FEES_NUMBER = "9300000001"
PRICE = 5_000  # naira


class StoreAccountTestCase(CollectTestCase):
    def setUp(self):
        super().setUp()
        self.finance = self.members["accountant"]
        self.ok(self.push(STORE_ITEM, "ITEM-1", {"id": "ITEM-1", "name": "Mathematics textbook", "price": PRICE, "stock": 10}, who=self.finance))
        self.family = self.make_family("Bello", owes=100_000)
        self.student = families.active_students(self.family).first()
        self.fees_account = collection_accounts.register(
            self.family, provider="sandbox", account_number=FEES_NUMBER, connection=self.connection, actor=self.owner,
        )

    # -- helpers --------------------------------------------------------------------------------------

    def sell(self, sale_id="SALE-1", quantity=2, *, method="Family account", student_code=None, **over):
        body = {
            "id": sale_id, "studentId": student_code or self.student.student_code, "studentName": self.student.full_name, "className": "Primary 3",
            "items": [{"itemId": "ITEM-1", "quantity": quantity}], "method": method, "reference": "", "note": "",
        }
        body.update(over)
        return self.push(STORE_SALE, sale_id, body, who=self.finance)

    def sell_on_account(self, sale_id="SALE-1", quantity=2):
        self.ok(self.sell(sale_id, quantity))
        accounts.drain()
        return StoreCharge.objects.get(sale_id=sale_id)

    def store_account(self):
        return collection_accounts.live_account(self.family, AccountPurpose.STORE)

    def pay_into(self, number, naira, **over):
        result = sandbox_tools.deliver(self.connection, receiving_account_reference=number, amount_minor=naira * N, sender_name="Payer", **over)
        self.assertEqual(result.outcome, "processed")
        return BankTransaction.objects.order_by("-created_at").first()

    def fees_owed(self):
        return fee_ledger.family_position(self.family).outstanding

    def store_path(self, rest=""):
        return f"/api/v1/schools/{self.school.id}/store/{rest}"


class SellingOnAccountTests(StoreAccountTestCase):
    def test_a_sale_on_account_charges_the_family_and_makes_its_store_account(self):
        charge = self.sell_on_account(quantity=2)
        self.assertEqual((charge.family, charge.student, charge.amount_minor, charge.status), (self.family, self.student, 2 * PRICE * N, ChargeStatus.OPEN))
        self.assertEqual(charge.description, "2 x Mathematics textbook")
        self.assertEqual(self.stored(STORE_ITEM, "ITEM-1").payload["stock"], 8)  # handed over now
        sale = self.stored(STORE_SALE, "SALE-1").payload
        self.assertEqual((sale["method"], sale["reference"], sale["familyId"]), ("Family account", "", str(self.family.id)))
        store = self.store_account()
        self.assertIsNotNone(store)
        self.assertEqual((store.purpose, store.status), (AccountPurpose.STORE, AccountStatus.ACTIVE))
        self.assertNotEqual(store.account_number, FEES_NUMBER)  # its own number, never the fees account's
        self.fees_account.refresh_from_db()
        self.assertEqual(self.fees_account.purpose, AccountPurpose.FEES)
        self.assertEqual(self.fees_owed(), 100_000 * N)  # school fees are untouched

    def test_a_second_sale_uses_the_same_store_account(self):
        self.sell_on_account("SALE-1")
        first = self.store_account()
        self.sell_on_account("SALE-2", quantity=1)
        self.assertEqual(self.store_account(), first)
        self.assertEqual(StoreAccountRequest.objects.filter(family=self.family).count(), 1)
        self.assertEqual(ledger.position(self.family).outstanding_minor, 3 * PRICE * N)

    def test_a_cash_sale_is_exactly_as_before(self):
        self.ok(self.sell(method="Cash"))
        self.assertFalse(StoreCharge.objects.exists())
        self.assertFalse(StoreAccountRequest.objects.exists())

    def test_only_a_student_on_the_register_can_buy_on_account(self):
        self.rejected(self.sell(student_code="S-UNKNOWN"), "not on the school's register")
        self.assertEqual(self.stored(STORE_ITEM, "ITEM-1").payload["stock"], 10)

    def test_buying_on_account_needs_a_collection_provider(self):
        type(self.connection).objects.filter(pk=self.connection.pk).update(is_active_provider=False)
        self.rejected(self.sell(), "Connect a collection provider")
        self.assertFalse(StoreCharge.objects.exists())


class MoneyNeverMixesTests(StoreAccountTestCase):
    def test_money_paid_into_the_store_account_pays_only_store_items(self):
        charge = self.sell_on_account(quantity=2)
        tx = self.pay_into(self.store_account().account_number, 2 * PRICE)
        tx.refresh_from_db()
        self.assertEqual((tx.reconciliation_status, tx.family), ("matched", self.family))
        charge.refresh_from_db()
        self.assertEqual(charge.status, ChargeStatus.PAID)
        self.assertEqual(self.fees_owed(), 100_000 * N)  # not a kobo of it went to fees
        self.assertFalse(TransactionAllocation.objects.filter(transaction=tx).exists())
        self.assertEqual(self.store_account().status, AccountStatus.DORMANT)  # nothing more is owed to the store
        self.assertIn("store account", " ".join(r.get("text", "") for r in tx.match_reasons))

    def test_an_overpayment_into_the_store_account_is_store_credit_never_fee_credit(self):
        self.sell_on_account(quantity=1)
        self.pay_into(self.store_account().account_number, PRICE + 3_000)
        self.assertEqual(ledger.credit_balance(self.family), 3_000 * N)
        self.assertEqual(fee_ledger.credit_balance(self.family), 0)
        self.assertEqual(self.fees_owed(), 100_000 * N)
        # The store credit pays for the family's next store purchase by itself.
        charge = self.sell_on_account("SALE-2", quantity=1)
        self.assertEqual(ledger.outstanding(charge), (PRICE - 3_000) * N)
        self.assertEqual(ledger.credit_balance(self.family), 0)

    def test_money_paid_into_the_fees_account_never_pays_store_items(self):
        charge = self.sell_on_account(quantity=2)
        self.pay_into(FEES_NUMBER, 100_000 + 20_000)  # all the fees, and more
        self.assertEqual(self.fees_owed(), 0)
        self.assertEqual(fee_ledger.credit_balance(self.family), 20_000 * N)  # fee credit...
        charge.refresh_from_db()
        self.assertEqual(charge.status, ChargeStatus.OPEN)  # ...which never touches the store
        self.assertEqual(ledger.position(self.family).outstanding_minor, 2 * PRICE * N)

    def test_paying_the_same_store_payment_twice_records_it_once(self):
        self.sell_on_account(quantity=1)
        number = self.store_account().account_number
        self.pay_into(number, PRICE, external_transaction_id="ST-1")
        sandbox_tools.deliver(self.connection, receiving_account_reference=number, amount_minor=PRICE * N, external_transaction_id="ST-1", narration="again")
        self.assertEqual(ledger.credit_balance(self.family), 0)
        self.assertEqual(ledger.position(self.family).paid_minor, PRICE * N)

    def test_a_store_payment_cannot_be_moved_to_fees_in_review(self):
        self.sell_on_account(quantity=1)
        tx = self.pay_into(self.store_account().account_number, PRICE)
        with self.assertRaises(BankRejected) as refused:
            review.decide(self.owner, tx.id, action="unrelated_income", note="moving it")
        self.assertEqual(refused.exception.code, "store_payment")


class CounterAndVoidTests(StoreAccountTestCase):
    def test_a_counter_payment_settles_a_sale_on_account(self):
        charge = self.sell_on_account(quantity=2)
        self.client.force_authenticate(self.finance.user)
        too_much = self.client.post(self.store_path(f"charges/{charge.id}/payments/"), {"amount": 3 * PRICE, "method": "Cash"}, format="json")
        self.assertEqual((too_much.status_code, too_much.json()["code"]), (400, "too_much"))
        no_ref = self.client.post(self.store_path(f"charges/{charge.id}/payments/"), {"amount": PRICE, "method": "POS"}, format="json")
        self.assertEqual(no_ref.json()["code"], "reference_required")
        paid = self.client.post(self.store_path(f"charges/{charge.id}/payments/"), {"amount": 2 * PRICE, "method": "Cash"}, format="json")
        self.assertEqual(paid.status_code, 201, paid.content)
        charge.refresh_from_db()
        self.assertEqual(charge.status, ChargeStatus.PAID)
        self.assertEqual(self.store_account().status, AccountStatus.DORMANT)

    def test_voiding_a_sale_on_account_voids_the_charge_and_keeps_what_was_paid_as_store_credit(self):
        charge = self.sell_on_account(quantity=2)
        ledger.record_counter_payment(self.finance, charge.id, amount_naira=4_000, method="Cash")
        sale = self.stored(STORE_SALE, "SALE-1").payload
        self.ok(self.push(STORE_SALE, "SALE-1", {**sale, "voidedReason": "wrong child"}, operation="update", who=self.finance))
        charge.refresh_from_db()
        self.assertEqual((charge.status, charge.void_reason), (ChargeStatus.VOID, "wrong child"))
        self.assertEqual(ledger.credit_balance(self.family), 4_000 * N)
        self.assertEqual(ledger.position(self.family).outstanding_minor, 0)
        self.assertEqual(self.stored(STORE_ITEM, "ITEM-1").payload["stock"], 10)
        self.assertEqual(self.store_account().status, AccountStatus.DORMANT)

    def test_store_credit_can_be_refunded_with_a_reason(self):
        self.sell_on_account(quantity=1)
        self.pay_into(self.store_account().account_number, PRICE + 2_000)
        self.client.force_authenticate(self.finance.user)
        path = self.store_path(f"families/{self.family.id}/refunds/")
        self.assertEqual(self.client.post(path, {"amount": 2_000, "method": "Cash"}, format="json").json()["code"], "reason_required")
        self.assertEqual(self.client.post(path, {"amount": 5_000, "method": "Cash", "reason": "x"}, format="json").json()["code"], "too_much")
        done = self.client.post(path, {"amount": 2_000, "method": "Cash", "reason": "Left the school"}, format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual(ledger.credit_balance(self.family), 0)


class StoreAccountRequestTests(StoreAccountTestCase):
    def test_a_provider_that_refuses_a_second_account_is_explained(self):
        inject_fault(ProviderRejected("account_limit", "You cannot reserve more than 1 account(s) for a customer."), match="SOS-ST-")
        self.ok(self.sell())
        accounts.drain()
        request = StoreAccountRequest.objects.get()
        self.assertEqual(request.status, RequestStatus.FAILED)
        self.assertIn("two accounts per customer", request.error_message)
        self.assertIn("cannot reserve more than 1 account", request.error_message)
        self.assertIsNone(self.store_account())
        self.assertEqual(StoreCharge.objects.get().status, ChargeStatus.OPEN)  # the sale stands; only the account waits
        # Once the provider allows it, the Finance Office tries again.
        self.client.force_authenticate(self.finance.user)
        again = self.client.post(self.store_path(f"families/{self.family.id}/account/"), format="json")
        self.assertEqual(again.status_code, 202, again.content)
        accounts.drain()
        self.assertIsNotNone(self.store_account())

    def test_the_fees_number_handed_back_is_never_used_for_the_store(self):
        same = ProvisionedAccount(account_number=FEES_NUMBER, provider_account_ref="X-1", account_name="Bello", bank_name="Sandbox Bank")
        with mock.patch.object(SandboxConnector, "provision_family_collection_account", return_value=same):
            self.ok(self.sell())
            accounts.drain()
        request = StoreAccountRequest.objects.get()
        self.assertEqual((request.status, request.error_code), (RequestStatus.FAILED, "second_account_refused"))
        self.assertIn("two accounts per customer", request.error_message)
        self.assertIsNone(self.store_account())
        self.assertEqual(collection_accounts.live_account(self.family), self.fees_account)


class WhatPeopleSeeTests(StoreAccountTestCase):
    def test_the_family_statement_shows_store_items_apart_from_fees(self):
        self.sell_on_account(quantity=2)
        built = statements.build(self.family)
        self.assertEqual(built["position"]["outstandingMinor"], 100_000 * N)  # fees only
        self.assertEqual(built["store"]["outstandingMinor"], 2 * PRICE * N)
        self.assertEqual(built["store"]["charges"][0]["description"], "2 x Mathematics textbook")
        purposes = [a["purpose"] for a in built["collectionAccounts"]]
        self.assertEqual(purposes, ["fees", "store"])  # the fees account always first
        self.assertEqual(built["collectionAccounts"][1]["purposeLabel"], "Store items")
        self.assertEqual([a["purpose"] for a in built["store"]["accounts"]], ["store"])

    def test_the_finance_office_sees_who_owes_the_store(self):
        self.sell_on_account(quantity=2)
        self.client.force_authenticate(self.finance.user)
        listed = self.client.get(self.store_path("families/"), {"owing": "1"})
        self.assertEqual(listed.status_code, 200, listed.content)
        row = listed.json()["families"][0]
        self.assertEqual((row["family"]["id"], row["outstandingMinor"]), (str(self.family.id), 2 * PRICE * N))
        self.assertEqual(row["accountRequest"]["status"], "done")
        self.client.force_authenticate(self.members["teacher"].user)
        self.assertEqual(self.client.get(self.store_path("families/")).status_code, 403)

    def test_merging_families_brings_their_store_debts_along(self):
        charge = self.sell_on_account(quantity=1)
        other = self.make_family("Bello2", owes=0)
        merging.merge(self.family, other, actor=self.owner, reason="Same household")
        charge.refresh_from_db()
        self.assertEqual(charge.family, other)
        self.assertEqual(ledger.position(other).outstanding_minor, PRICE * N)
