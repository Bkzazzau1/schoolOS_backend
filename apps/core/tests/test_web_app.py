"""The web app's address may call the API from a browser; nothing else may, and nothing but the API."""

from django.test import TestCase, override_settings

APP = "https://app.skulgen.com"


@override_settings(WEB_APP_ORIGINS=[APP])
class WebAppAccessTests(TestCase):
    def test_the_web_app_is_told_it_may_read_api_answers(self):
        response = self.client.get("/api/v1/me/", HTTP_ORIGIN=APP)
        self.assertEqual(response.status_code, 401)  # still has to sign in
        self.assertEqual(response["Access-Control-Allow-Origin"], APP)
        self.assertIn("Origin", response["Vary"])
        self.assertNotIn("Access-Control-Allow-Credentials", response)

    def test_the_browsers_question_before_a_request_is_answered_without_running_it(self):
        response = self.client.options(
            "/api/v1/auth/token/", HTTP_ORIGIN=APP,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST", HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,content-type",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["Access-Control-Allow-Origin"], APP)
        self.assertIn("authorization", response["Access-Control-Allow-Headers"])
        self.assertIn("POST", response["Access-Control-Allow-Methods"])

    def test_any_other_address_is_told_nothing(self):
        for origin in ("https://evil.example", "http://app.skulgen.com", "https://app.skulgen.com.evil.example"):
            response = self.client.get("/api/v1/me/", HTTP_ORIGIN=origin)
            self.assertNotIn("Access-Control-Allow-Origin", response, origin)

    def test_only_the_api_is_opened_never_the_admin_or_console(self):
        for path in ("/admin/login/", "/console/union/login/"):
            response = self.client.get(path, HTTP_ORIGIN=APP)
            self.assertNotIn("Access-Control-Allow-Origin", response, path)

    @override_settings(WEB_APP_ORIGINS=[])
    def test_with_no_address_configured_nobody_is_allowed(self):
        response = self.client.get("/api/v1/me/", HTTP_ORIGIN=APP)
        self.assertNotIn("Access-Control-Allow-Origin", response)
