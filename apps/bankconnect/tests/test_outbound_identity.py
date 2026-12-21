"""SkulGen's server names itself when it calls a provider, and a refusal from the provider's firewall is never mistaken for a refused key.

Found live on 2026-12-21: Paystack's firewall (Cloudflare, "Error 1010: Access denied") turned away every call made with Python's default
client name, so a school's correct test key was reported as "The provider did not accept these credentials"."""

import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.billing.providers import PaystackProvider
from apps.core.outbound import USER_AGENT

from ..providers import base
from ..providers.monnify import MonnifyConnector, clear_token_cache
from ..providers.paystack import PaystackConnector
from ..providers.transport import HttpResult, UrllibTransport, use_transport
from .base import BankTestCase
from .fake_transport import FakeTransport, ok

#: What Paystack's firewall answered SkulGen's server on 2026-12-21.
CLOUDFLARE_1010 = json.dumps({
    "type": "https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-1xxx-errors/error-1010/",
    "title": "Error 1010: Access denied", "status": 403,
})
FIREWALL_PAGE = "<html><head><title>Attention Required! | Cloudflare</title></head><body>Sorry, you have been blocked</body></html>"
PAYSTACK_PATH = "/dedicated_account/available_providers"


def firewall_json():
    return HttpResult(403, json.loads(CLOUDFLARE_1010), CLOUDFLARE_1010)


class _Answer:
    status = 200

    def __init__(self, body: bytes):
        self.body = body

    def read(self, *_):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ClientNameTests(SimpleTestCase):
    def test_the_provider_transport_names_itself_skulgen(self):
        with mock.patch("apps.bankconnect.providers.transport.urlrequest.urlopen", return_value=_Answer(b"{}")) as opened:
            UrllibTransport().request("GET", "https://api.paystack.co/x", headers={"Authorization": "Bearer k"})
        request = opened.call_args.args[0]
        self.assertEqual(request.get_header("User-agent"), USER_AGENT)
        self.assertNotIn("Python-urllib", request.get_header("User-agent"))
        self.assertEqual(request.get_header("Authorization"), "Bearer k")

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_SKULGEN-BILLING", PAYSTACK_API_BASE_URL="https://api.paystack.co")
    def test_skulgens_own_billing_names_itself_skulgen_to_paystack(self):
        with mock.patch("apps.billing.providers.urlrequest.urlopen", return_value=_Answer(b'{"status": true}')) as opened:
            PaystackProvider()._json_request("GET", "/transaction/verify/x")
        self.assertEqual(opened.call_args.args[0].get_header("User-agent"), USER_AGENT)


class FirewallIsNotABadKeyTests(SimpleTestCase):
    def test_paystacks_firewall_is_reported_as_such_not_as_a_refused_key(self):
        server = FakeTransport().on("GET", PAYSTACK_PATH, firewall_json())
        with use_transport(server), self.assertRaises(base.ProviderBlocked) as caught:
            PaystackConnector().validate_credentials(environment="test", credentials={"secret_key": "sk_test_GOOD"}, settings={})
        self.assertEqual(caught.exception.code, "provider_blocked")
        self.assertIn("not a problem with your keys", caught.exception.message)
        self.assertNotIsInstance(caught.exception, base.BadCredentials)

    def test_a_key_paystack_itself_refuses_is_still_a_refused_key(self):
        refusal = ok({"status": False, "message": "Invalid key"}, 401)
        server = FakeTransport().on("GET", PAYSTACK_PATH, refusal).on("GET", "/customer", refusal)
        with use_transport(server), self.assertRaises(base.BadCredentials):
            PaystackConnector().validate_credentials(environment="test", credentials={"secret_key": "sk_test_BAD"}, settings={})

    def test_a_firewall_page_in_front_of_monnify_is_reported_as_such(self):
        clear_token_cache()
        self.addCleanup(clear_token_cache)
        server = FakeTransport().on("POST", "/api/v1/auth/login", HttpResult(403, None, FIREWALL_PAGE))
        credentials = {"api_key": "MK_TEST_X", "secret_key": "SECRET_X", "contract_code": "123"}
        with use_transport(server), self.assertRaises(base.ProviderBlocked) as caught:
            MonnifyConnector().validate_credentials(environment="test", credentials=credentials, settings={})
        self.assertEqual(caught.exception.code, "provider_blocked")


class ConnectThroughAFirewallTests(BankTestCase):
    def test_the_school_is_told_its_keys_were_not_checked_and_nothing_is_saved(self):
        server = FakeTransport().on("GET", PAYSTACK_PATH, firewall_json())
        with use_transport(server):
            response = self.api_post("connections/", {"provider": "paystack", "environment": "test", "credentials": {"secret_key": "sk_test_GOOD"}})
        self.assertEqual((response.status_code, response.json()["code"]), (400, "provider_blocked"))
        self.assertIn("your keys were not checked", response.json()["message"])
        self.assertEqual(self.api_get("connections/").json()["connections"], [])
