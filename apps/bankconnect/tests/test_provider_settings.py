"""A provider's non-secret settings (which bank a Paystack family account is issued from) and the payment-notification address a school
is shown: what the app is told so it can offer a list, how a typed bank name from an older app is understood, and that the address is
whole."""

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from ..providers.paystack import PaystackConnector
from .base import BankTestCase
from .fake_transport import FakeTransport, ok

LIVE_KEY = "sk_live_UNIQUE-PAYSTACK-SETTINGS-1"


class ChoiceMatchingTests(SimpleTestCase):
    def setUp(self):
        (self.bank,) = PaystackConnector.info.setting_fields

    def test_a_bank_typed_the_way_a_person_would_type_it_is_understood(self):
        for typed, meant in (
            ("Wema Bank", "wema-bank"), ("WEMA-BANK", "wema-bank"), ("wema", "wema-bank"), ("wema-bank", "wema-bank"),
            ("Paystack-Titan", "titan-paystack"), ("titan", "titan-paystack"), ("Titan Paystack", "titan-paystack"),
            ("test bank", "test-bank"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(self.bank.match_choice(typed), meant)

    def test_anything_else_is_not_guessed(self):
        for typed in ("GTBank", "we", "", "   ", "bank", "Access Bank"):
            with self.subTest(typed=typed):
                self.assertIsNone(self.bank.match_choice(typed))

    def test_each_mode_has_its_own_banks(self):
        self.assertEqual(self.bank.choices_for("live"), ("wema-bank", "titan-paystack"))
        self.assertEqual(self.bank.choices_for("test"), ("test-bank",))


class ProviderSettingsApiTests(BankTestCase):
    def provider(self, code):
        providers = self.api_get("providers/").json()["providers"]
        return next(p for p in providers if p["code"] == code)

    def test_the_app_is_told_each_bank_by_name_and_the_mode_it_belongs_to(self):
        (field,) = self.provider("paystack")["settingFields"]
        self.assertEqual(field["choices"], ["wema-bank", "titan-paystack", "test-bank"])  # what older app builds read
        self.assertEqual(
            field["options"],
            [
                {"value": "wema-bank", "label": "Wema Bank", "environments": ["live"]},
                {"value": "titan-paystack", "label": "Paystack-Titan", "environments": ["live"]},
                {"value": "test-bank", "label": "Test bank (test mode only)", "environments": ["test"]},
            ],
        )

    def test_a_setting_with_no_list_has_no_options(self):
        (field,) = self.provider("monnify")["settingFields"]
        self.assertEqual((field["name"], field["options"], field["default"]), ("preferred_bank_code", [], "50515"))

    def connect_paystack(self, bank):
        from ..providers.transport import use_transport

        server = FakeTransport().on("GET", "/dedicated_account/available_providers", ok({"status": True, "data": []}))
        with use_transport(server):
            return self.api_post(
                "connections/",
                {"provider": "paystack", "environment": "live", "credentials": {"secret_key": LIVE_KEY}, "settings": {"preferred_bank": bank}},
            )

    def test_a_bank_name_typed_into_an_older_app_is_saved_as_the_bank_meant(self):
        response = self.connect_paystack("Paystack Titan")
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(response.json()["connection"]["settings"], {"preferred_bank": "titan-paystack"})

    def test_a_bank_paystack_does_not_offer_is_refused_by_name(self):
        response = self.connect_paystack("GTBank")
        self.assertEqual((response.status_code, response.json()["code"]), (400, "invalid_setting"))
        self.assertEqual(response.json()["message"], "Choose one of: Wema Bank, Paystack-Titan, Test bank (test mode only).")

    def test_the_test_bank_is_refused_in_live_mode_by_name(self):
        response = self.connect_paystack("test-bank")
        self.assertEqual((response.status_code, response.json()["code"]), (400, "invalid_setting"))
        self.assertEqual(response.json()["message"], "In live mode, choose one of: Wema Bank, Paystack-Titan.")


class WebhookAddressTests(BankTestCase):
    def test_the_address_is_the_whole_public_address_by_default(self):
        self.assertEqual(settings.SCHOOLOS_PUBLIC_API_URL, f"{settings.PUBLIC_BASE_URL}/api/v1")

    @override_settings(SCHOOLOS_PUBLIC_API_URL="https://api.skulgen.com/api/v1")
    def test_a_school_is_shown_the_whole_address_to_paste(self):
        connection, hook = self.connected()
        body = self.api_get(f"connections/{connection['id']}/webhook/").json()["webhook"]
        self.assertEqual(body["url"], f"https://api.skulgen.com/api/v1/{hook}")
        self.assertTrue(body["url"].startswith("https://api.skulgen.com/api/v1/bank-webhooks/sandbox/"))
