from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.releases import services
from apps.releases.models import AppRelease
from apps.releases.services import ReleaseProblem

User = get_user_model()
PASSWORD = "a-long-test-password-1"
APP = "https://app.skulgen.com"


def headers(channel="apk", build=27, origin=None):
    out = {"HTTP_X_SKULGEN_CHANNEL": channel, "HTTP_X_SKULGEN_BUILD": str(build)}
    if origin:
        out["HTTP_ORIGIN"] = origin
    return out


@override_settings(
    WEB_APP_ORIGINS=[APP], SIGN_IN_WEB_URL=APP, APP_DOWNLOAD_URL="https://skulgen.com/download/",
    PLAY_STORE_URL="https://play.google.com/store/apps/details?id=com.skulgen.app",
)
class BlockingOlderBuildsTests(TestCase):
    url = "/api/v1/app/release/?channel=apk"

    def test_with_nothing_released_every_build_may_continue(self):
        response = self.client.get(self.url, **headers(build=1))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["latestBuild"])

    def test_an_older_build_is_refused_with_where_to_get_the_new_one(self):
        services.record("apk", 28, version="1.0.0")
        response = self.client.get(self.url, **headers(build=27))
        self.assertEqual(response.status_code, 426)
        body = response.json()
        self.assertEqual(body["code"], "update_required")
        self.assertEqual((body["latestBuild"], body["yourBuild"]), (28, 27))
        self.assertEqual(body["downloadUrl"], "https://skulgen.com/download/")
        self.assertIn("Update the app", body["message"])

    def test_the_newest_build_and_newer_ones_continue(self):
        services.record("apk", 28)
        for build in (28, 29):
            response = self.client.get(self.url, **headers(build=build))
            self.assertEqual(response.status_code, 200, build)
            self.assertEqual(response.json()["latestBuild"], 28)

    def test_every_call_is_refused_not_only_the_release_check(self):
        services.record("apk", 28)
        for path in ("/api/v1/auth/token/", "/api/v1/sync/push/", "/api/v1/schools/x/announcements/active/"):
            response = self.client.post(path, {}, content_type="application/json", **headers(build=27))
            self.assertEqual(response.status_code, 426, path)

    def test_each_channel_has_its_own_newest_build(self):
        services.record("apk", 30)
        services.record("play", 25)
        self.assertEqual(self.client.get("/api/v1/app/release/?channel=play", **headers("play", 25)).status_code, 200)
        self.assertEqual(self.client.get(self.url, **headers("apk", 29)).status_code, 426)
        refused = self.client.get("/api/v1/app/release/?channel=play", **headers("play", 24)).json()
        self.assertEqual(refused["downloadUrl"], "https://play.google.com/store/apps/details?id=com.skulgen.app")
        web = self.client.get(self.url, **headers("web", 1))
        self.assertEqual(web.status_code, 200)                     # nothing released on the web yet

    def test_calls_that_do_not_say_which_build_they_are_are_not_affected(self):
        services.record("apk", 28)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(self.url, HTTP_X_SKULGEN_CHANNEL="apk").status_code, 200)
        self.assertEqual(self.client.get(self.url, **headers("apk", "abc")).status_code, 200)
        self.assertEqual(self.client.get(self.url, **headers("other", 1)).status_code, 200)

    def test_pages_outside_the_api_are_not_affected(self):
        services.record("web", 28)
        response = self.client.get("/invite/nope/", **headers("web", 1))
        self.assertNotEqual(response.status_code, 426)

    def test_the_web_app_can_read_the_refusal_and_may_send_the_headers(self):
        services.record("web", 28)
        refused = self.client.get(self.url, **headers("web", 27, origin=APP))
        self.assertEqual(refused.status_code, 426)
        self.assertEqual(refused["Access-Control-Allow-Origin"], APP)
        self.assertEqual(refused.json()["downloadUrl"], APP)
        preflight = self.client.options(
            self.url, HTTP_ORIGIN=APP, HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="x-skulgen-channel, x-skulgen-build",
        )
        self.assertEqual(preflight.status_code, 204)
        allowed = preflight["Access-Control-Allow-Headers"]
        self.assertIn("x-skulgen-channel", allowed)
        self.assertIn("x-skulgen-build", allowed)

    def test_a_withdrawn_release_blocks_nothing_and_the_one_before_applies_again(self):
        services.record("apk", 28)
        mistake, _ = services.record("apk", 99)
        self.assertEqual(self.client.get(self.url, **headers(build=28)).status_code, 426)
        services.withdraw(mistake)
        self.assertEqual(self.client.get(self.url, **headers(build=28)).status_code, 200)
        self.assertEqual(self.client.get(self.url, **headers(build=27)).status_code, 426)

    def test_an_unknown_channel_is_refused_by_the_release_check(self):
        self.assertEqual(self.client.get("/api/v1/app/release/?channel=nope").status_code, 400)


class RecordingReleasesTests(TestCase):
    def test_recording_the_same_build_again_changes_nothing(self):
        first, created = services.record("web", 28, version="1.0.0")
        again, created_again = services.record("web", "28")
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.id, again.id)
        self.assertEqual(AppRelease.objects.count(), 1)

    def test_an_older_build_than_the_newest_is_refused(self):
        services.record("web", 28)
        with self.assertRaisesMessage(ReleaseProblem, "older than build 28"):
            services.record("web", 27)

    def test_bad_input_is_refused(self):
        for channel, build in [("nope", 1), ("web", 0), ("web", "abc"), ("", 3)]:
            with self.assertRaises(ReleaseProblem, msg=(channel, build)):
                services.record(channel, build)

    def test_a_withdrawn_build_can_be_recorded_again_later(self):
        release, _ = services.record("apk", 28)
        services.withdraw(release)
        with self.assertRaises(ReleaseProblem):
            services.withdraw(release)
        again, created = services.record("apk", 28)
        self.assertTrue(created)
        self.assertNotEqual(again.id, release.id)

    def test_the_release_command(self):
        out = StringIO()
        call_command("record_app_release", "apk", "28", "--app-version", "1.0.0", stdout=out)
        self.assertIn("Recorded apk build 28", out.getvalue())
        call_command("record_app_release", "apk", "28", stdout=out)
        self.assertIn("already recorded", out.getvalue())
        with self.assertRaisesMessage(CommandError, "older than build 28"):
            call_command("record_app_release", "apk", "27", stdout=out)
        self.assertEqual(services.latest("apk").version, "1.0.0")


class ReleasesConsoleTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("ops@skulgen.com", PASSWORD, is_staff=True)
        self.url = reverse("console:releases")

    def test_only_platform_staff_can_open_it(self):
        self.client.force_login(User.objects.create_user("owner@school.ng", PASSWORD))
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.staff)
        response = self.client.get(self.url)
        self.assertContains(response, "Every release blocks the one before it")
        self.assertContains(response, "Android, from Google Play")

    def test_staff_can_record_a_play_release_and_withdraw_it(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url, {"action": "record", "channel": "play", "build": "28", "version": "1.0.0"}, follow=True)
        self.assertContains(response, "build 28 recorded")
        release = services.latest("play")
        self.assertEqual((release.build, release.recorded_by), (28, self.staff))
        response = self.client.post(self.url, {"action": "record", "channel": "play", "build": "20"}, follow=True)
        self.assertContains(response, "older than build 28")
        response = self.client.post(self.url, {"action": "withdraw", "release_id": release.id}, follow=True)
        self.assertContains(response, "build 28 withdrawn")
        self.assertIsNone(services.latest("play"))
        self.assertEqual(AppRelease.objects.get(id=release.id).withdrawn_by, self.staff)
