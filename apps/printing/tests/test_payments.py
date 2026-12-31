"""Paying for an order (docs/features/print.md 7, 8): the deposit before it is confirmed, the balance before it goes
out, Paystack and bank transfers, SkulGen staff letting a payment go, and who may pay."""

import hashlib
import hmac
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.exceptions import PermissionDenied

from apps.billing import payment_routes
from apps.billing.models import PaymentAttempt
from apps.core.errors import Rejected
from apps.media.constants import Status as MediaStatus
from apps.media.models import MediaAsset
from apps.printing import payments, states
from apps.printing.models import PrintOrder, PrintOrderEvent, PrintPayment, PrintPriceBand

from .base import NORTH, SOUTH, PrintTestCase

SECRET = "sk_test_print_secret"
TRANSFER = dict(PRINT_TRANSFER_BANK="Test Bank", PRINT_TRANSFER_ACCOUNT_NAME="SkulGen Ltd",
                PRINT_TRANSFER_ACCOUNT_NUMBER="0123456789")


@override_settings(PAYSTACK_SECRET_KEY=SECRET, PAYSTACK_API_BASE_URL="https://api.paystack.co",
                   PRINT_PAYSTACK_CALLBACK_URL="https://app.skulgen.com/print/paid")
class PaymentTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.pupil(self.primary, "Amina", "Bello")
        self.pupil(self.primary, "Musa", "Danjuma")
        PrintPriceBand.objects.update(placeholder=False)
        self.paystack_calls = []
        self.verified = {}
        patch = mock.patch("apps.billing.providers.PaystackProvider._json_request", side_effect=self.paystack)
        patch.start()
        self.addCleanup(patch.stop)
        self.staff_user = get_user_model().objects.create_user("ops@skulgen.com", "x-unused-x", is_staff=True)

    # -- Paystack, standing in ----------------------------------------------------------------------------------

    def paystack(self, method, path, payload=None):
        self.paystack_calls.append((method, path, payload))
        if path == "/transaction/initialize":
            return {"status": True, "data": {"authorization_url": "https://checkout.paystack.com/abc",
                                             "access_code": "AC-1", "reference": payload["reference"]}}
        return {"status": True, "data": self.verified}

    def webhook(self, reference, amount, currency="NGN", **extra):
        raw = json.dumps({"event": "charge.success", "data": {
            "id": 991, "reference": reference, "status": "success", "amount": amount, "currency": currency, **extra,
        }}).encode()
        signature = hmac.new(SECRET.encode(), raw, hashlib.sha512).hexdigest()
        response = self.client.post("/api/v1/billing/webhooks/paystack/", data=raw, content_type="application/json",
                                    HTTP_X_PAYSTACK_SIGNATURE=signature)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    # -- helpers ------------------------------------------------------------------------------------------------

    def approved_order(self):
        order = self.order()
        return self.approved(order)

    def pay(self, order, body=None, who=None, status=201):
        response = self.post(f"orders/{order['id']}/pay/", {"method": "paystack", **(body or {})}, who=who)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def model(self, order) -> PrintOrder:
        return PrintOrder.objects.get(id=order["id"])

    def to_quality_check(self, order):
        found = self.model(order)
        for to in ("assigned", "in_production", "quality_check"):
            states.move(found, to, by=states.STAFF, action="test", staff_user=self.staff_user)
        return found

    def proof(self, order, who=None, status=201):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        response = self.client.post(
            f"/api/v1/schools/{self.school.id}/media/assets/?membership={who.id}",
            {"ownerType": "print_order_payment", "ownerId": order["id"], "category": "print_payment_proof",
             "fileName": "teller.pdf", "mimeType": "application/pdf", "byteSize": 2048, "sha256": "a" * 64},
            format="json",
        )
        self.assertEqual(response.status_code, status, response.content)
        if status != 201:
            return None
        body = response.json()
        asset_id = (body.get("asset") or body)["id"]
        MediaAsset.objects.filter(id=asset_id).update(status=MediaStatus.AVAILABLE)
        return asset_id

    # -- online -------------------------------------------------------------------------------------------------

    def test_paying_the_deposit_online_confirms_the_order(self):
        order = self.approved_order()
        self.assertEqual((order["state"], order["payment"]["depositDueMinor"]), ("awaiting_payment", 310000))
        self.assertTrue(order["may"]["pay"])
        paying = self.pay(order)
        started = paying["startedPayment"]
        self.assertEqual((started["amountMinor"], started["part"], started["status"]), (310000, "deposit", "pending"))
        self.assertEqual(started["checkoutUrl"], "https://checkout.paystack.com/abc")
        self.assertTrue(started["reference"].startswith("skp-"))
        _, _, sent = self.paystack_calls[0]
        self.assertEqual((sent["amount"], sent["currency"]), ("310000", "NGN"))
        self.assertEqual(sent["callback_url"], "https://app.skulgen.com/print/paid")
        self.assertEqual(paying["state"], "awaiting_payment")

        self.assertEqual(self.webhook(started["reference"], 310000)["status"], "processed")
        after = self.detail(order)
        self.assertEqual((after["state"], after["paidMinor"], after["balanceMinor"]), ("confirmed", 310000, 310000))
        self.assertEqual(after["payment"]["items"][0]["status"], "succeeded")
        actions = [e["action"] for e in after["events"]]
        self.assertEqual(actions[-3:], ["payment_started", "paid", "confirmed"])

    def test_the_app_cannot_set_the_amount(self):
        order = self.approved_order()
        started = self.pay(order, {"amountMinor": 1, "amount": 1, "currency": "USD"})["startedPayment"]
        self.assertEqual((started["amountMinor"], started["currency"]), (310000, "NGN"))

    def test_tapping_pay_twice_opens_one_checkout(self):
        order = self.approved_order()
        first = self.pay(order)["startedPayment"]
        again = self.pay(order)["startedPayment"]
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.paystack_calls), 1)
        # Asking for something else closes the open checkout.
        full = self.pay(order, {"part": "full"})["startedPayment"]
        self.assertEqual(full["amountMinor"], 620000)
        self.assertEqual(PrintPayment.objects.get(id=first["id"]).status, "cancelled")

    def test_paying_everything_at_once(self):
        order = self.approved_order()
        started = self.pay(order, {"part": "full"})["startedPayment"]
        self.webhook(started["reference"], 620000)
        after = self.detail(order)
        self.assertEqual((after["state"], after["balanceMinor"]), ("confirmed", 0))
        self.assertEqual(after["payment"]["blocked"], "paid")
        refused = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "paid"))

    def test_the_same_payment_told_twice_counts_once(self):
        order = self.approved_order()
        reference = self.pay(order)["startedPayment"]["reference"]
        self.webhook(reference, 310000)
        self.assertTrue(self.webhook(reference, 310000)["duplicate"])
        # Told again in a different message (a retry with another field), and checked by the school too.
        self.webhook(reference, 310000, channel="card")
        self.verified = {"id": 991, "reference": reference, "status": "success", "amount": 310000, "currency": "NGN"}
        payment = PrintPayment.objects.get(reference=reference)
        self.post(f"orders/{order['id']}/payments/{payment.id}/check/")
        self.assertEqual(self.model(order).paid_minor, 310000)
        self.assertEqual(PrintOrderEvent.objects.filter(order_id=order["id"], action="paid").count(), 1)

    def test_the_amount_currency_and_reference_are_checked(self):
        order = self.approved_order()
        reference = self.pay(order)["startedPayment"]["reference"]
        self.webhook(reference, 100)
        found = self.model(order)
        self.assertEqual((found.state, found.paid_minor), ("awaiting_payment", 0))
        payment = PrintPayment.objects.get(reference=reference)
        self.assertEqual(payment.status, "failed")
        self.assertTrue(PrintOrderEvent.objects.filter(order=found, action="payment_mismatch").exists())
        # Even the right amount afterwards does not count a payment already found wrong.
        self.webhook(reference, 310000, channel="again")
        self.assertEqual(self.model(order).paid_minor, 0)

        reference = self.pay(order)["startedPayment"]["reference"]
        self.webhook(reference, 310000, currency="USD")
        self.assertEqual(self.model(order).paid_minor, 0)
        self.assertEqual(payments._does_not_match(PrintPayment.objects.get(reference=reference),
                                                  {"status": "success", "reference": "skp-other", "amount": 310000,
                                                   "currency": "NGN"}), "The payment reference does not match.")

    def test_checking_with_paystack_after_coming_back(self):
        order = self.approved_order()
        started = self.pay(order)["startedPayment"]
        self.verified = {"id": 5, "reference": started["reference"], "status": "abandoned", "amount": 310000,
                         "currency": "NGN"}
        response = self.post(f"orders/{order['id']}/payments/{started['id']}/check/")
        self.assertEqual((response.status_code, response.json()["state"]), (200, "awaiting_payment"))
        self.verified["status"] = "success"
        self.assertEqual(self.post(f"orders/{order['id']}/payments/{started['id']}/check/").json()["state"], "confirmed")
        self.assertEqual(self.paystack_calls[-1][1], f"/transaction/verify/{started['reference']}")

    def test_print_and_subscription_payments_never_cross(self):
        order = self.approved_order()
        reference = self.pay(order)["startedPayment"]["reference"]
        with mock.patch("apps.billing.payments.settle_payment_attempt") as subscription:
            self.assertEqual(self.webhook(reference, 310000)["status"], "processed")
            subscription.assert_not_called()
            # A subscription bill's reference never reaches print orders, and an unknown print one changes nothing.
            subscription.side_effect = PaymentAttempt.DoesNotExist
            self.assertEqual(self.webhook("sos-not-a-print-payment", 310000)["status"], "ignored")
            self.assertEqual(subscription.call_count, 1)
            self.assertEqual(self.webhook("skp-no-such-payment", 310000)["status"], "ignored")
            self.assertEqual(subscription.call_count, 1)
        self.assertEqual(self.model(order).paid_minor, 310000)
        with self.assertRaises(ValueError):
            payment_routes.register("sos-", lambda *a: True)
        with self.assertRaises(ValueError):
            payment_routes.register("skp-", lambda *a: True)

    def test_paying_online_needs_skulgen_s_paystack(self):
        order = self.approved_order()
        with override_settings(PAYSTACK_SECRET_KEY=""):
            refused = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"})
            self.assertEqual(refused.json()["code"], "online_unavailable")
            self.assertFalse(self.detail(order)["payment"]["online"])
        self.assertFalse(PrintPayment.objects.exists())

    def test_a_refusal_from_paystack_is_kept_as_a_failed_try(self):
        order = self.approved_order()
        from apps.billing.providers import PaymentProviderError
        with mock.patch("apps.billing.providers.PaystackProvider._json_request",
                        side_effect=PaymentProviderError("Paystack said no.")):
            refused = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "paystack_error"))
        self.assertEqual(PrintPayment.objects.get().status, "failed")

    # -- before it goes out, and SkulGen letting it go ----------------------------------------------------------

    def test_the_balance_is_due_before_the_order_is_sent_out(self):
        order = self.approved_order()
        self.webhook(self.pay(order)["startedPayment"]["reference"], 310000)
        found = self.to_quality_check(order)
        with self.assertRaisesMessage(Rejected, "balance has not been paid"):
            states.move(found, "dispatched", by=states.STAFF, action="test", staff_user=self.staff_user)
        self.webhook(self.pay(order)["startedPayment"]["reference"], 310000)
        found.refresh_from_db()
        states.move(found, "dispatched", by=states.STAFF, action="test", staff_user=self.staff_user)
        self.assertEqual(self.model(order).state, "dispatched")

    def test_no_one_confirms_an_order_whose_deposit_is_not_paid(self):
        order = self.approved_order()
        with self.assertRaisesMessage(Rejected, "deposit has not been paid"):
            states.move(self.model(order), "confirmed", by=states.STAFF, action="test", staff_user=self.staff_user)

    def test_skulgen_staff_may_let_the_deposit_or_the_balance_go_saying_why(self):
        order = self.approved_order()
        with self.assertRaises(PermissionDenied):
            payments.waive(self.owner.user, order["id"], "deposit", "Trusted school")
        with self.assertRaises(Rejected):
            payments.waive(self.staff_user, order["id"], "deposit", " ")
        payments.waive(self.staff_user, order["id"], "deposit", "A school we know well")
        after = self.detail(order)
        self.assertEqual((after["state"], after["payment"]["depositWaived"]), ("confirmed", True))
        event = PrintOrderEvent.objects.get(order_id=order["id"], action="deposit_waived")
        self.assertEqual((event.staff_user, event.reason), (self.staff_user, "A school we know well"))
        found = self.to_quality_check(order)
        payments.waive(self.staff_user, order["id"], "balance", "Pays on delivery, agreed by phone")
        found.refresh_from_db()
        states.move(found, "dispatched", by=states.STAFF, action="test", staff_user=self.staff_user)
        # Still owed, and still payable.
        after = self.detail(order)
        self.assertEqual((after["balanceMinor"], after["may"]["pay"]), (620000, True))

    # -- placeholder prices -------------------------------------------------------------------------------------

    def test_nobody_pays_a_placeholder_price(self):
        PrintPriceBand.objects.update(placeholder=True)
        order = self.approved_order()
        self.assertEqual(order["payment"]["blocked"], "placeholder_price")
        self.assertFalse(order["may"]["pay"])
        refused = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "placeholder_price"))
        with self.assertRaises(Rejected):
            payments.waive(self.staff_user, order["id"], "deposit", "Just this once")
        # When the real prices come, the approver takes the approval back and approves again at the real price.
        self.assertTrue(order["may"]["withdrawApproval"])
        back = self.act(order, "withdraw-approval", {"reason": "Real prices are out"})
        self.assertEqual((back["state"], back["price"]["final"]), ("awaiting_approval", False))
        PrintPriceBand.objects.update(placeholder=False)
        again = self.act(order, "approve", {"expectedTotalMinor": back["price"]["totalMinor"]})
        self.assertEqual((again["payment"]["blocked"], again["may"]["pay"]), ("", True))
        self.pay(order)

    def test_an_approval_is_taken_back_only_while_nothing_is_paid(self):
        order = self.approved_order()
        self.webhook(self.pay(order)["startedPayment"]["reference"], 310000)
        self.assertFalse(self.detail(order)["may"]["withdrawApproval"])
        self.act(order, "withdraw-approval", status=422)

    def test_a_deposit_paid_while_skulgen_held_the_order_confirms_it_when_released(self):
        order = self.approved_order()
        reference = self.pay(order)["startedPayment"]["reference"]
        found = self.model(order)
        states.move(found, "on_hold", by=states.STAFF, action="held", staff_user=self.staff_user, reason="Checking")
        self.assertEqual(self.detail(order)["payment"]["blocked"], "not_payable")
        self.webhook(reference, 310000)
        found.refresh_from_db()
        self.assertEqual((found.state, found.paid_minor), ("on_hold", 310000))
        states.move(found, "awaiting_payment", by=states.STAFF, action="released", staff_user=self.staff_user)
        self.assertEqual(self.model(order).state, "confirmed")

    def test_a_free_order_is_confirmed_when_it_is_approved(self):
        order = self.order()
        PrintOrder.objects.filter(id=order["id"]).update(discount_minor=10**9)
        approved = self.approved(order)
        self.assertEqual((approved["state"], approved["price"]["totalMinor"]), ("confirmed", 0))
        self.assertEqual(approved["payment"]["blocked"], "paid")

    # -- cancelling ---------------------------------------------------------------------------------------------

    def test_once_anything_is_paid_only_skulgen_cancels(self):
        order = self.approved_order()
        self.webhook(self.pay(order)["startedPayment"]["reference"], 310000)
        refused = self.post(f"orders/{order['id']}/cancel/", {"reason": "Changed our minds"})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "paid"))
        self.assertFalse(self.detail(order)["may"]["cancel"])

    def test_a_checkout_paid_after_the_order_was_cancelled_is_kept_for_skulgen_to_return(self):
        order = self.approved_order()
        reference = self.pay(order)["startedPayment"]["reference"]
        self.act(order, "cancel", {"reason": "Ordered the wrong term"})
        self.assertEqual(PrintPayment.objects.get(reference=reference).status, "cancelled")
        self.webhook(reference, 310000)
        found = self.model(order)
        self.assertEqual((found.state, found.paid_minor), ("cancelled", 310000))
        self.assertTrue(PrintOrderEvent.objects.filter(order=found, action="paid_after_cancel").exists())

    # -- bank transfers -----------------------------------------------------------------------------------------

    @override_settings(**TRANSFER)
    def test_a_bank_transfer_waits_for_skulgen_to_check_its_proof(self):
        order = self.approved_order()
        transfer = order["payment"]["transfer"]
        self.assertEqual((transfer["accountNumber"], transfer["narration"]), ("0123456789", order["reference"]))
        self.proof(order, who=self.members["teacher"], status=403)
        asset_id = self.proof(order)
        sent = self.pay(order, {"method": "transfer", "proofAssetId": asset_id, "note": "Paid from Zenith"})
        started = sent["startedPayment"]
        self.assertEqual((started["status"], started["amountMinor"], started["hasProof"]),
                         ("awaiting_check", 310000, True))
        self.assertEqual((sent["state"], sent["may"]["pay"], sent["payment"]["blocked"]),
                         ("awaiting_payment", False, "awaiting_check"))
        # While SkulGen checks it: no second payment, no cancelling, no taking the approval back.
        self.assertEqual(self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}).json()["code"],
                         "awaiting_check")
        self.assertEqual(self.post(f"orders/{order['id']}/cancel/", {"reason": "x"}).json()["code"], "paid")
        self.act(order, "withdraw-approval", status=422)
        with self.assertRaises(PermissionDenied):
            payments.confirm_transfer(self.owner.user, started["reference"])
        payments.confirm_transfer(self.staff_user, started["reference"], "Seen on the statement")
        after = self.detail(order)
        self.assertEqual((after["state"], after["paidMinor"]), ("confirmed", 310000))
        self.assertEqual(PrintPayment.objects.get(reference=started["reference"]).checked_by, self.staff_user)
        with self.assertRaises(Rejected):
            payments.confirm_transfer(self.staff_user, started["reference"])

    @override_settings(**TRANSFER)
    def test_a_refused_transfer_says_why_and_the_school_may_pay_again(self):
        order = self.approved_order()
        asset_id = self.proof(order)
        started = self.pay(order, {"method": "transfer", "proofAssetId": asset_id})["startedPayment"]
        with self.assertRaises(Rejected):
            payments.reject_transfer(self.staff_user, started["reference"], "")
        payments.reject_transfer(self.staff_user, started["reference"], "Nothing arrived in our account")
        after = self.detail(order)
        self.assertEqual(after["payment"]["items"][0]["problem"], "Nothing arrived in our account")
        self.assertEqual((after["paidMinor"], after["may"]["pay"]), (0, True))
        # The same proof is not sent twice.
        again = self.post(f"orders/{order['id']}/pay/", {"method": "transfer", "proofAssetId": asset_id})
        self.assertEqual(again.status_code, 422)

    @override_settings(**TRANSFER)
    def test_a_proof_must_be_this_orders_and_checked(self):
        order = self.approved_order()
        asset_id = self.proof(order)
        MediaAsset.objects.filter(id=asset_id).update(status=MediaStatus.UPLOADED)
        refused = self.post(f"orders/{order['id']}/pay/", {"method": "transfer", "proofAssetId": asset_id})
        self.assertEqual(refused.json()["code"], "proof_not_ready")
        other = self.approved_order()
        MediaAsset.objects.filter(id=asset_id).update(status=MediaStatus.AVAILABLE)
        refused = self.post(f"orders/{other['id']}/pay/", {"method": "transfer", "proofAssetId": asset_id})
        self.assertEqual(refused.status_code, 422)

    @override_settings(**TRANSFER)
    def test_skulgen_staff_check_transfers_with_the_command_until_the_console_has_it(self):
        import io
        import os
        import tempfile

        from django.core.management import CommandError, call_command

        from apps.media.storage import get_storage

        order = self.approved_order()
        asset_id = self.proof(order)
        get_storage().write_bytes(MediaAsset.objects.get(id=asset_id).storage_key, b"%PDF-1.4 teller",
                                  mime_type="application/pdf")
        started = self.pay(order, {"method": "transfer", "proofAssetId": asset_id})["startedPayment"]
        out = io.StringIO()
        call_command("print_payments", "waiting", stdout=out)
        self.assertIn(started["reference"], out.getvalue())
        saved = os.path.join(tempfile.mkdtemp(prefix="skulgen_proof_"), "proof.pdf")
        call_command("print_payments", "proof", started["reference"], saved, stdout=out)
        with open(saved, "rb") as found:
            self.assertEqual(found.read(), b"%PDF-1.4 teller")
        with self.assertRaises(CommandError):
            call_command("print_payments", "accept", started["reference"], "--by", self.owner.user.email)
        call_command("print_payments", "accept", started["reference"], "--by", "OPS@skulgen.com", stdout=out)
        self.assertEqual(self.model(order).state, "confirmed")
        empty = io.StringIO()
        call_command("print_payments", "waiting", stdout=empty)
        self.assertIn("No bank transfers", empty.getvalue())
        with self.assertRaises(CommandError):
            call_command("print_payments", "waive", order["id"], "balance", "--by", "ops@skulgen.com", "--reason", " ")
        call_command("print_payments", "waive", order["id"], "balance", "--by", "ops@skulgen.com", "--reason", "Agreed",
                     stdout=out)
        self.assertEqual(self.model(order).balance_waived_reason, "Agreed")

    def test_transfers_wait_until_skulgen_sets_its_account(self):
        order = self.approved_order()
        self.assertIsNone(order["payment"]["transfer"])
        refused = self.post(f"orders/{order['id']}/pay/", {"method": "transfer", "proofAssetId": "x"})
        self.assertEqual(refused.json()["code"], "transfer_unavailable")


@override_settings(PAYSTACK_SECRET_KEY=SECRET)
class WhoPaysTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.pupil(self.primary, "Amina", "Bello")
        self.pupil(self.jss, "Tunde", "Bakare")
        PrintPriceBand.objects.update(placeholder=False)
        self.accountant = self.members["accountant"]
        patch = mock.patch("apps.billing.providers.PaystackProvider._json_request", side_effect=lambda m, p, b=None: {
            "status": True, "data": {"authorization_url": "https://checkout.paystack.com/x", "access_code": "A",
                                     "reference": (b or {}).get("reference", "")}})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_administrator_pays_only_with_the_owners_duty(self):
        order = self.approved(self.order())
        refused = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}, who=self.admin)
        self.assertEqual(refused.status_code, 403)
        self.assertFalse(self.detail(order, who=self.admin)["may"]["pay"])
        self.give_duty(self.admin, "printing.pay")
        response = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}, who=self.admin)
        self.assertEqual(response.status_code, 201, response.content)

    def test_the_finance_officer_sees_and_pays_approved_orders_only_with_the_duty(self):
        draft = self.order()
        approved = self.approved(self.order())
        self.assertEqual(self.get("orders/", who=self.accountant).status_code, 403)
        self.give_duty(self.accountant, "printing.pay")
        listed = [o["id"] for o in self.get("orders/", who=self.accountant).json()["orders"]]
        self.assertEqual(listed, [approved["id"]])
        self.assertEqual(self.get(f"orders/{draft['id']}/", who=self.accountant).status_code, 404)
        seen = self.detail(approved, who=self.accountant)
        # The price and the payments; never the pupils, the files or the history.
        for hidden in ("check", "files", "events"):
            self.assertNotIn(hidden, seen)
        self.assertNotIn("Amina", json.dumps(seen))
        file_id = self.detail(approved)["files"]["items"][0]["id"]
        self.client.force_authenticate(self.accountant.user)
        response = self.client.get(self.url(f"orders/{approved['id']}/files/{file_id}/"),
                                   {"membership": str(self.accountant.id)})
        self.assertEqual(response.status_code, 404)
        # Nothing but paying.
        for action, body in (("cancel", {"reason": "x"}), ("withdraw-approval", {})):
            self.assertEqual(self.post(f"orders/{approved['id']}/{action}/", body, who=self.accountant).status_code, 403)
        self.assertEqual(self.post("orders/", {"requestId": "f1", "product": "report_card", "termId": str(self.term.id),
                                               "classIds": [str(self.primary.id)]}, who=self.accountant).status_code, 403)
        response = self.post(f"orders/{approved['id']}/pay/", {"method": "paystack"}, who=self.accountant)
        self.assertEqual(response.status_code, 201, response.content)

    def test_a_finance_officer_limited_to_one_campus_pays_only_that_campuss_orders(self):
        primary = self.approved(self.order(classes=[self.primary]))
        secondary = self.approved(self.order(classes=[self.jss]))
        self.give_duty(self.accountant, "printing.pay")
        self.limit(self.accountant, SOUTH)
        listed = [o["id"] for o in self.get("orders/", who=self.accountant).json()["orders"]]
        self.assertEqual(listed, [secondary["id"]])
        refused = self.post(f"orders/{primary['id']}/pay/", {"method": "paystack"}, who=self.accountant)
        self.assertEqual(refused.status_code, 404)
        self.assertNotEqual(NORTH, SOUTH)

    def test_the_principal_and_everyone_else_never_pay(self):
        order = self.approved(self.order(classes=[self.jss]))
        self.give_duty(self.principal, "printing.order", "printing.pay")
        self.assertEqual(self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}, who=self.principal).status_code,
                         403)
        for role in ("teacher", "parent", "student", "staff"):
            response = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}, who=self.members[role])
            self.assertEqual(response.status_code, 403, role)
        response = self.post(f"orders/{order['id']}/pay/", {"method": "paystack"}, who=self.other_owner,
                             school=self.other_school)
        self.assertIn(response.status_code, (403, 404))
        self.assertFalse(PrintPayment.objects.exists())
