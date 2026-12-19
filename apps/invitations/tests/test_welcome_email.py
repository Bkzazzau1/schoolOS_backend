from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from apps.invitations import service, welcome
from apps.invitations.models import StaffLink
from apps.staff.tests.helpers import fresh_phone

from .helpers import InviteTestCase

User = get_user_model()


@override_settings(SIGN_IN_WEB_URL="https://app.skulgen.com", APP_DOWNLOAD_URL="https://skulgen.com/download/")
class WelcomeTestCase(InviteTestCase):
    def approve_new_staff(self, *, execute=True, **over):
        """Propose and approve someone whose email has no account yet, the way the app
        does it, running what happens after the approval is saved. Returns staff_id."""
        self.phone = over.pop("phone", None) or fresh_phone()
        over.setdefault("email", "zainab@school.ng")
        over.setdefault("name", "Zainab Musa")
        over.setdefault("systemRole", "teacher")
        self.ok(self.propose(phone=self.phone, nin="12345678901", gross=345678, **over))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=execute):
            approved = self.approve(self.owner, self.last_proposal_id)
        self.assertEqual(approved.status_code, 200, approved.json())
        return approved.json()["staffId"]

    def link(self, staff_id):
        return StaffLink.objects.select_related("membership__user").get(school=self.school, staff_id=staff_id)


class SentOnApprovalTests(WelcomeTestCase):
    def test_a_new_staff_member_is_told_how_to_sign_in_but_never_the_password(self):
        staff_id = self.approve_new_staff()
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["zainab@school.ng"])
        self.assertEqual(message.subject, "Your SkulGen login for BrightGate")
        self.assertEqual(message.from_email, "BrightGate Academy Office via SkulGen <no-reply@skulgen.com>")
        self.assertEqual(message.reply_to, ["office@brightgate.schoolos.ng"])
        for expected in [
            "Hello Zainab Musa", "Role: Teacher", "Sign in with: zainab@school.ng",
            "your phone number, written as 11 digits starting with 0",
            f"the number ending in {self.phone[-3:]}",
            "https://app.skulgen.com", "https://skulgen.com/download/",
            "choose your own password", "complete your registration", "Forgot password?",
            "reply to let the school know",
        ]:
            self.assertIn(expected, message.body)
        # Not the password, and nothing else private.
        for private in [self.phone, self.phone[1:], "12345678901", "345678", "Mathematics", "/invite/"]:
            self.assertNotIn(private, message.body)
        # The login really does take the phone number, so the email is true.
        self.assertTrue(User.objects.get(email="zainab@school.ng").check_password(self.phone))
        link = self.link(staff_id)
        self.assertIsNotNone(link.welcome_sent_at)
        self.assertEqual(link.welcome_error, "")

    def test_it_is_sent_only_once_the_approval_is_saved(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.ok(self.propose(email="zainab@school.ng", phone=fresh_phone()))
            mail.outbox.clear()
            self.approve(self.owner, self.last_proposal_id)
        self.assertEqual(len(mail.outbox), 0)                # not yet: nothing has been saved
        for callback in callbacks:
            callback()
        self.assertEqual(len(mail.outbox), 1)

    def test_someone_whose_email_already_has_an_account_gets_only_the_invitation(self):
        User.objects.create_user("zainab@school.ng", "a-long-existing-password-1")
        self.approve_new_staff()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/invite/", mail.outbox[0].body)
        self.assertNotIn("Your SkulGen login", mail.outbox[0].subject)

    def test_without_an_official_address_it_does_not_offer_a_reply(self):
        self.school.official_email = ""
        self.school.save()
        self.approve_new_staff()
        self.assertEqual(mail.outbox[0].reply_to, [])
        self.assertIn("you can ignore this email.", mail.outbox[0].body)
        self.assertNotIn("reply to", mail.outbox[0].body)

    def test_if_the_phone_number_on_the_record_changed_it_does_not_point_at_the_wrong_one(self):
        staff_id = self.approve_new_staff(execute=False)
        record = self.stored("owner_staff_profile", staff_id)
        record.payload = {**record.payload, "personal": {**record.payload["personal"], "phone": "08059998877"}}
        record.save()
        self.assertTrue(welcome.send_welcome(self.link(staff_id).id))
        body = mail.outbox[-1].body
        self.assertIn("your phone number, written as 11 digits", body)
        self.assertNotIn("ending in", body)

    def test_a_failed_send_is_kept_without_the_password_and_the_owner_can_see_it(self):
        with mock.patch("apps.invitations.welcome.EmailMultiAlternatives.send", side_effect=ConnectionError("down")):
            staff_id = self.approve_new_staff()
        link = self.link(staff_id)
        self.assertIsNone(link.welcome_sent_at)
        self.assertEqual(link.welcome_error, "ConnectionError")
        login = service.describe(self.school, staff_id)["login"]
        self.assertEqual((login["welcomeSentAt"], login["welcomeFailed"]), (None, True))
        # The approval itself went through.
        self.assertTrue(User.objects.get(email="zainab@school.ng").must_change_password)


class WhatTheOwnerSeesTests(WelcomeTestCase):
    def test_the_status_says_whether_they_have_signed_in_yet(self):
        staff_id = self.approve_new_staff()
        info = service.describe(self.school, staff_id)
        self.assertEqual((info["status"], info["linked"]), ("none", True))
        login = info["login"]
        self.assertEqual(login["email"], "zainab@school.ng")
        self.assertEqual((login["passwordChosen"], login["madeAtApproval"], login["welcomeFailed"]), (False, True, False))
        self.assertIsNotNone(login["welcomeSentAt"])
        self.assertNotIn(self.phone, str(info))

        user = User.objects.get(email="zainab@school.ng")
        user.must_change_password = False
        user.save()
        self.assertTrue(service.describe(self.school, staff_id)["login"]["passwordChosen"])

    def test_a_login_from_an_accepted_invitation_is_described_too(self):
        staff_id, token = self.staff_with_link(email="musa@school.ng", systemRole="teacher")
        self.assertNotIn("login", service.describe(self.school, staff_id))
        self.accept(token, self.new_person_body())
        login = service.describe(self.school, staff_id)["login"]
        self.assertEqual((login["passwordChosen"], login["madeAtApproval"], login["welcomeSentAt"]), (True, False, None))


class SendingAgainTests(WelcomeTestCase):
    def setUp(self):
        super().setUp()
        self.staff_id = self.approve_new_staff()
        self.url = f"/api/v1/owner/schools/{self.school.id}/staff/{self.staff_id}/welcome/"
        self.a_while_ago()

    def a_while_ago(self):
        StaffLink.objects.filter(staff_id=self.staff_id).update(welcome_sent_at=timezone.now() - timedelta(minutes=5))

    def post(self, who, url=None):
        mail.outbox.clear()
        self.client.force_authenticate(who.user)
        return self.client.post(url or self.url, {}, format="json")

    def test_the_owner_principal_and_administrator_can_send_it_again(self):
        for role in ("proprietor", "principal", "administrator"):
            self.a_while_ago()
            response = self.post(self.members[role])
            self.assertEqual(response.status_code, 200, (role, response.json()))
            self.assertEqual(len(mail.outbox), 1, role)
            self.assertEqual(mail.outbox[0].to, ["zainab@school.ng"])
            sent = response.json()["login"]["welcomeSentAt"]
            self.assertGreater(datetime.fromisoformat(sent), timezone.now() - timedelta(seconds=30))

    def test_other_roles_and_other_schools_cannot(self):
        for who in (self.members["teacher"], self.members["parent"], self.members["staff"], self.other_owner):
            self.assertIn(self.post(who).status_code, (403, 404), who.role)
        self.assertEqual(mail.outbox, [])
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 401)

    def test_not_twice_within_a_minute(self):
        self.assertEqual(self.post(self.owner).status_code, 200)
        response = self.post(self.owner)
        self.assertEqual((response.status_code, response.json()["code"]), (429, "too_soon"))
        self.assertEqual(mail.outbox, [])

    def test_not_once_they_have_signed_in_and_chosen_a_password(self):
        user = User.objects.get(email="zainab@school.ng")
        user.set_password("their-own-new-password-1")
        user.must_change_password = False
        user.save()
        response = self.post(self.owner)
        self.assertEqual((response.status_code, response.json()["code"]), (409, "already_signed_in"))
        self.assertIn("Forgot password?", response.json()["message"])
        self.assertEqual(mail.outbox, [])

    def test_not_for_someone_without_a_login(self):
        staff_id = self.make_staff_no_bootstrap(email="nologin@school.ng")
        url = f"/api/v1/owner/schools/{self.school.id}/staff/{staff_id}/welcome/"
        response = self.post(self.owner, url=url)
        self.assertEqual((response.status_code, response.json()["code"]), (404, "not_linked"))

    def test_not_for_a_login_made_from_an_invitation(self):
        staff_id, token = self.staff_with_link(email="musa@school.ng", systemRole="teacher")
        self.accept(token, self.new_person_body())
        response = self.post(self.owner, url=f"/api/v1/owner/schools/{self.school.id}/staff/{staff_id}/welcome/")
        self.assertEqual((response.status_code, response.json()["code"]), (409, "already_signed_in"))

    def test_a_failure_is_reported_in_words_the_app_shows(self):
        with mock.patch("apps.invitations.welcome.EmailMultiAlternatives.send", side_effect=ConnectionError("down")):
            response = self.post(self.owner)
        self.assertEqual((response.status_code, response.json()["code"]), (422, "email_failed"))
        self.assertTrue(service.describe(self.school, self.staff_id)["login"]["welcomeFailed"])
        # Once mail works again, the error clears.
        self.assertEqual(self.post(self.owner).status_code, 200)
        self.assertFalse(service.describe(self.school, self.staff_id)["login"]["welcomeFailed"])

    def test_sending_the_invitation_again_to_someone_with_a_login_changes_nothing(self):
        profile = self.stored("owner_staff_profile", self.staff_id)
        profile.payload = {**profile.payload, "onboardingStatus": "submitted"}
        profile.save()
        self.client.force_authenticate(self.owner.user)
        response = self.client.post(
            f"/api/v1/owner/schools/{self.school.id}/staff/{self.staff_id}/invitation/",
            {"email": "other@school.ng"}, format="json",
        )
        self.assertEqual((response.status_code, response.json()["code"]), (409, "already_linked"))
        self.assertEqual(self.profile(self.staff_id)["onboardingStatus"], "submitted")
        self.assertEqual(self.profile(self.staff_id)["onboardingEmail"], "zainab@school.ng")
