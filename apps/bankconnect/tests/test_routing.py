"""Schools of one organisation that share ONE provider account. The provider sends every payment to the one address set in its dashboard,
so a payment into school B's family account can arrive at school A's address. It is recorded at the school whose family account it was paid
into - and only ever between connections of the same organisation made with the very same credential."""

from apps.organizations.models import Organization
from apps.receivables import collection_accounts, families
from apps.receivables.models.collection import AccountStatus
from apps.smartcollect.tests.base import CollectTestCase

from .. import provider_connections, routing, sandbox_tools, webhooks
from ..constants import ConnectionStatus, WebhookStatus
from ..models import BankAuditEvent, BankTransaction
from ..providers import registry

A_NUMBER, B_NUMBER = "9100000001", "9200000002"


class SharedProviderAccountTests(CollectTestCase):
    def setUp(self):
        super().setUp()
        self.group = Organization.objects.create(name="Crescent Schools", slug="crescent-schools")
        for school in (self.school, self.other_school):
            school.organization = self.group
            school.save(update_fields=["organization"])
        self.family_a = self.make_family("Adamu", owes=0)
        self.account(self.family_a, self.connection, A_NUMBER, self.owner)
        self.family_b = families.create_family(self.other_school, display_name="Musa family", actor=self.other_owner)

    # -- helpers ------------------------------------------------------------------------------------

    def account(self, family, connection, number, actor, **kw):
        return collection_accounts.register(family, provider=connection.provider, account_number=number, connection=connection, actor=actor, **kw)

    def sister(self, key="sandbox-key-1"):
        """School B connects the same provider account (or, with another key, a different one) and gives its family an account."""
        connection = self.connect_provider(school=self.other_school, owner=self.other_owner, credentials={"sandbox_key": key})
        self.account(self.family_b, connection, B_NUMBER, self.other_owner)
        return connection

    def pay_at_a(self, number, **over):
        """A payment the provider sends to school A's address, the only one set in its dashboard."""
        return sandbox_tools.deliver(self.connection, receiving_account_reference=number, amount_minor=50_000_00, sender_name="Payer", **over)

    # -- passing a payment on ------------------------------------------------------------------------

    def test_a_payment_into_a_sister_schools_family_account_is_recorded_at_that_school(self):
        b = self.sister()
        result = self.pay_at_a(B_NUMBER)
        self.assertEqual((result.outcome, result.created), ("processed", 1))
        row = BankTransaction.objects.get()
        self.assertEqual((row.school, row.connection), (self.other_school, b))
        self.assertEqual(row.family, self.family_b)  # matched by the account it was paid into, at school B
        self.assertEqual(row.reconciliation_status, "matched")
        self.assertFalse(BankTransaction.objects.filter(school=self.school).exists())
        routed = BankAuditEvent.objects.get(kind="payment_routed")
        self.assertEqual((routed.school, routed.connection, routed.detail["via"]), (self.other_school, b, str(self.connection.id)))
        b.refresh_from_db()
        self.assertEqual(b.webhook_status, WebhookStatus.ACTIVE)  # its payments are arriving, through the shared address

    def test_a_payment_into_this_schools_own_account_stays_here(self):
        self.sister()
        self.pay_at_a(A_NUMBER)
        row = BankTransaction.objects.get()
        self.assertEqual((row.school, row.connection, row.family), (self.school, self.connection, self.family_a))
        self.assertFalse(BankAuditEvent.objects.filter(kind="payment_routed").exists())

    def test_one_delivery_can_carry_payments_for_both_schools(self):
        b = self.sister()
        self.pay_at_a(B_NUMBER)
        self.pay_at_a(A_NUMBER)
        self.assertEqual(
            sorted((r.school_id, r.connection_id) for r in BankTransaction.objects.all()),
            sorted([(self.other_school.id, b.id), (self.school.id, self.connection.id)]),
        )

    # -- never between strangers ---------------------------------------------------------------------

    def test_a_school_of_another_organisation_never_receives_a_payment(self):
        self.sister()
        self.other_school.organization = Organization.objects.create(name="Elsewhere", slug="elsewhere")
        self.other_school.save(update_fields=["organization"])
        self.pay_at_a(B_NUMBER)
        row = BankTransaction.objects.get()
        self.assertEqual((row.school, row.connection, row.family), (self.school, self.connection, None))
        self.assertEqual(row.reconciliation_status, "unmatched")  # left for a person at the school it arrived at, as before

    def test_schools_with_no_organisation_never_share(self):
        self.sister()
        for school in (self.school, self.other_school):
            school.organization = None
            school.save(update_fields=["organization"])
        self.pay_at_a(B_NUMBER)
        self.assertEqual(BankTransaction.objects.get().school, self.school)

    def test_a_different_provider_key_is_never_shared(self):
        self.sister(key="sandbox-key-2")
        self.pay_at_a(B_NUMBER)
        self.assertEqual(BankTransaction.objects.get().school, self.school)

    def test_a_sister_connection_that_is_not_in_use_receives_nothing(self):
        b = self.sister()
        type(b).objects.filter(pk=b.pk).update(status=ConnectionStatus.DISABLED, is_active_provider=False)
        self.pay_at_a(B_NUMBER)
        self.assertEqual(BankTransaction.objects.get().school, self.school)

    # -- when the number does not say for certain ----------------------------------------------------

    def test_an_account_number_no_school_has_stays_where_it_arrived(self):
        self.sister()
        self.pay_at_a("9999999999")
        row = BankTransaction.objects.get()
        self.assertEqual((row.school, row.reconciliation_status), (self.school, "unmatched"))

    def test_a_number_both_schools_hold_is_not_passed_on(self):
        b = self.sister()
        other = families.create_family(self.other_school, display_name="Twin family", actor=self.other_owner)
        self.account(other, b, A_NUMBER, self.other_owner)  # the same number at school B too: it does not say which school
        self.pay_at_a(A_NUMBER)
        row = BankTransaction.objects.get()
        self.assertEqual((row.school, row.family), (self.school, self.family_a))

    def test_the_same_payment_is_never_recorded_at_two_schools(self):
        b = self.sister()
        self.pay_at_a(B_NUMBER, external_transaction_id="PAY-1", narration="first")
        self.pay_at_a(B_NUMBER, external_transaction_id="PAY-1", narration="sent again, changed in transit")
        self.assertEqual(BankTransaction.objects.count(), 1)
        self.assertEqual(BankTransaction.objects.get().connection, b)

    def test_a_payment_recorded_here_before_is_not_recorded_again_at_the_sister_school(self):
        self.pay_at_a(B_NUMBER, external_transaction_id="PAY-2")  # before school B connected: kept here, unmatched
        self.sister()
        self.pay_at_a(B_NUMBER, external_transaction_id="PAY-2", narration="redelivered")
        self.assertEqual(BankTransaction.objects.count(), 1)
        self.assertEqual(BankTransaction.objects.get().school, self.school)

    # -- account events ------------------------------------------------------------------------------

    def test_an_account_ready_event_for_a_sister_schools_account_reaches_it(self):
        b = self.connect_provider(school=self.other_school, owner=self.other_owner)
        waiting = self.account(self.family_b, b, B_NUMBER, self.other_owner, provisioned=False)
        self.assertEqual(waiting.status, AccountStatus.PROVISIONING)
        body, headers = sandbox_tools.signed_account_event(self.connection, kind="ready", account_number=B_NUMBER)
        token = provider_connections.open_secret(self.connection)[provider_connections.WEBHOOK_KEY]
        self.assertEqual(webhooks.receive("sandbox", token, body, headers).outcome, "processed")
        waiting.refresh_from_db()
        self.assertNotEqual(waiting.status, AccountStatus.PROVISIONING)

    # -- what the school is told --------------------------------------------------------------------

    def test_the_webhook_setup_names_the_sister_school(self):
        self.assertNotIn("also connected", provider_connections.webhook_setup(self.owner, self.connection.id)["note"])
        self.sister()
        note = provider_connections.webhook_setup(self.owner, self.connection.id)["note"]
        self.assertIn(self.other_school.name, note)
        self.assertIn("one of these schools' addresses is enough", note)

    # -- the fingerprint ----------------------------------------------------------------------------

    def test_the_fingerprint_matches_the_same_key_and_never_holds_it(self):
        b = self.sister()
        self.assertTrue(self.connection.credential_fingerprint)
        self.assertEqual(self.connection.credential_fingerprint, b.credential_fingerprint)
        self.assertNotIn("sandbox-key-1", self.connection.credential_fingerprint)
        info = registry.get_connector("paystack").info
        one, two = routing.fingerprint(info, {"secret_key": "sk_test_one"}), routing.fingerprint(info, {"secret_key": "sk_test_two"})
        self.assertNotEqual(one, two)
        self.assertEqual(one, routing.fingerprint(info, {"secret_key": " sk_test_one "}))
        self.assertNotIn("sk_test_one", one)
        self.assertEqual(routing.fingerprint(info, {}), "")  # nothing to compare: never shared
        monnify = registry.get_connector("monnify").info
        self.assertNotEqual(
            routing.fingerprint(monnify, {"api_key": "K", "contract_code": "1"}), routing.fingerprint(monnify, {"api_key": "K", "contract_code": "2"}),
        )
