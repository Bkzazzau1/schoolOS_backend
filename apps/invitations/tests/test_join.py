"""Staff who register themselves from a link, and the owner who approves them (apps/invitations/join.py)."""

import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache

from apps.invitations.models import StaffJoinLink, StaffLink, StaffRegistration
from apps.notifications.models import Notification
from apps.schools.models import Membership
from apps.staff.tests.helpers import fresh_nin, fresh_phone
from apps.sync.models import SyncRecord

from .helpers import InviteTestCase

User = get_user_model()
JOIN = re.compile(r"https?://[^/\s]+/join/([^/\s]+)/")
CODE = re.compile(r"^\s+(\d{6})\s*$", re.M)
PASSWORD = "my-own-long-password-7"


def form(**over):
    body = {
        "name": "Hauwa Sule", "email": "hauwa@mail.ng", "phone": fresh_phone(), "nin": fresh_nin(),
        "gender": "Female", "dateOfBirth": "1992-03-08", "stateOfOrigin": "Kaduna", "address": "4 Ahmadu Bello Way",
        "jobTitle": "Primary 3 class teacher", "workArea": "Office / whole school", "level": "Bachelor degree",
        "institution": "Ahmadu Bello University", "course": "B.Ed. Primary Education", "year": "2015",
        "nextOfKinName": "Sule Bello", "nextOfKinPhone": fresh_phone(), "bankName": "Access Bank",
        "accountName": "Hauwa Sule", "accountNumber": "0123456789", "password": PASSWORD, "password2": PASSWORD,
    }
    body.update(over)
    return body


class JoinTestCase(InviteTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.host = {"HTTP_HOST": "brightgate.schoolos.ng"}
        self.base = f"/api/v1/owner/schools/{self.school.id}/staff-join/"

    def api(self, method, path="", body=None, who=None):
        self.client.force_authenticate((who or self.owner).user)
        with self.captureOnCommitCallbacks(execute=True):
            response = getattr(self.client, method)(self.base + path, body or {}, format="json")
        self.client.force_authenticate(None)
        return response

    def shared_token(self, who=None):
        response = self.api("post", "shared-link/", who=who)
        self.assertEqual(response.status_code, 200, response.json())
        return JOIN.search(response.json()["url"]).group(1)

    def post_form(self, token, **over):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f"/join/{token}/", form(**over), **self.host)

    def code_from_mail(self):
        return CODE.search(mail.outbox[-1].body).group(1)

    def enter_code(self, token, code):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f"/join/{token}/code/", {"code": code}, **self.host)

    def registered(self, **over):
        """Someone registered from the shared link and confirmed their email. Returns the proposal id."""
        token = self.shared_token()
        self.assertEqual(self.post_form(token, **over).status_code, 302)
        self.assertEqual(self.enter_code(token, self.code_from_mail()).status_code, 200)
        return StaffRegistration.objects.get(email=over.get("email", "hauwa@mail.ng")).proposal_id


class LinkTests(JoinTestCase):
    def test_the_shared_link_is_made_once_shown_again_and_can_be_replaced_or_turned_off(self):
        self.assertIsNone(self.api("get").json()["sharedLink"])
        first = self.shared_token()
        self.assertEqual(self.shared_token(who=self.members["administrator"]), first)
        self.assertEqual(self.api("get").json()["sharedLink"]["url"].split("/")[-2], first)
        self.assertEqual(self.client.get(f"/join/{first}/", **self.host).status_code, 200)

        fresh = JOIN.search(self.api("post", "shared-link/", {"fresh": True}).json()["url"]).group(1)
        self.assertNotEqual(fresh, first)
        self.assertEqual(self.client.get(f"/join/{first}/", **self.host).status_code, 404)
        self.api("delete", "shared-link/", who=self.members["principal"])
        self.assertEqual(self.client.get(f"/join/{fresh}/", **self.host).status_code, 404)
        self.assertFalse(StaffJoinLink.objects.filter(token_hash__contains=fresh).exists())  # never stored

    def test_only_the_owner_principal_and_administrator_invite(self):
        for role in ("teacher", "accountant", "parent", "staff"):
            self.assertEqual(self.api("get", who=self.members[role]).status_code, 403, role)
            self.assertEqual(self.api("post", "shared-link/", who=self.members[role]).status_code, 403, role)
        self.assertEqual(self.api("get", who=self.other_owner).status_code, 403)

    def test_an_emailed_invitation_carries_a_link_and_a_new_one_replaces_it(self):
        response = self.api("post", "invitations/", {"email": "Musa@Mail.ng"}, who=self.members["principal"])
        self.assertEqual((response.status_code, response.json()["status"]), (201, "sent"), response.json())
        self.assertEqual(mail.outbox[-1].to, ["musa@mail.ng"])
        first = JOIN.search(mail.outbox[-1].body).group(1)
        self.api("post", "invitations/", {"email": "musa@mail.ng"})
        self.assertEqual(self.client.get(f"/join/{first}/", **self.host).status_code, 404)
        second = JOIN.search(mail.outbox[-1].body).group(1)
        page = self.client.get(f"/join/{second}/", **self.host)
        self.assertContains(page, "musa@mail.ng")
        self.assertContains(page, "Join the staff of BrightGate")
        statuses = [item["status"] for item in self.api("get").json()["invitations"]]
        self.assertEqual(statuses, ["sent", "cancelled"])

    def test_someone_already_on_staff_is_not_invited(self):
        staff_id = self.make_staff(email="musa@school.ng")
        self.assertTrue(StaffLink.objects.filter(staff_id=staff_id).exists())
        response = self.api("post", "invitations/", {"email": "musa@school.ng"})
        self.assertEqual(response.status_code, 422)
        self.assertIn("already on your staff", response.json()["message"])


class RegisteringTests(JoinTestCase):
    def test_from_the_shared_link_the_code_sends_it_to_the_owner(self):
        token = self.shared_token(who=self.members["principal"])
        response = self.post_form(token)
        self.assertEqual((response.status_code, response["Location"]), (302, f"/join/{token}/code/"))
        reg = StaffRegistration.objects.get()
        self.assertEqual(reg.status, "unconfirmed")
        self.assertFalse(SyncRecord.objects.filter(entity_type="staff_proposal").exists())  # nothing for the owner yet
        self.assertNotIn(PASSWORD, reg.password_hash)
        code = self.code_from_mail()

        wrong = self.enter_code(token, "000000" if code != "000000" else "111111")
        self.assertContains(wrong, "not right", status_code=400)
        done = self.enter_code(token, code)
        self.assertContains(done, "Registration sent")
        reg.refresh_from_db()
        self.assertEqual(reg.status, "pending")
        proposal = SyncRecord.objects.get(entity_type="staff_proposal", entity_id=reg.proposal_id).payload
        self.assertEqual((proposal["name"], proposal["roleTitle"], proposal["systemRole"], proposal["status"]),
                         ("Hauwa Sule", "Primary 3 class teacher", "", "pending"))
        self.assertTrue(proposal["selfRegistered"])
        self.assertEqual(proposal["proposedByMembershipId"], str(self.members["principal"].id))
        self.assertEqual(proposal["details"]["academics"][0]["level"], "Bachelor degree")
        self.assertNotIn("0123456789", str(proposal))  # bank details never go on the proposal
        self.assertTrue(Notification.objects.filter(recipient=self.owner, kind="staff_proposal").exists())

    def test_from_an_emailed_link_it_goes_straight_to_the_owner_with_the_invited_address(self):
        self.api("post", "invitations/", {"email": "hauwa@mail.ng"})
        token = JOIN.search(mail.outbox[-1].body).group(1)
        response = self.post_form(token, email="someone-else@mail.ng")
        self.assertContains(response, "Registration sent")
        reg = StaffRegistration.objects.get()
        self.assertEqual((reg.email, reg.status), ("hauwa@mail.ng", "pending"))
        self.assertEqual(self.client.get(f"/join/{token}/", **self.host).status_code, 404)  # used once

    def test_a_real_browser_posts_the_form_past_the_csrf_check_and_the_page_is_private(self):
        from django.test import Client

        token = self.shared_token()
        browser = Client(enforce_csrf_checks=True)
        page = browser.get(f"/join/{token}/", **self.host)
        self.assertEqual(page["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", page["Cache-Control"])
        csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        with self.captureOnCommitCallbacks(execute=True):
            response = browser.post(f"/join/{token}/", {**form(), "csrfmiddlewaretoken": csrf},
                                    HTTP_ORIGIN="http://brightgate.schoolos.ng", **self.host)
        self.assertEqual((response.status_code, response["Location"]), (302, f"/join/{token}/code/"))

    def test_what_they_enter_is_checked_and_explained(self):
        token = self.shared_token()
        cases = [
            ({"nin": "123"}, "NIN"), ({"password2": "different-password-9"}, "not the same"),
            ({"password": "12345678", "password2": "12345678"}, "stronger password"),
            ({"workArea": "Moon base"}, "where in the school"), ({"accountNumber": ""}, "bank account"),
            ({"level": ""}, "highest qualification"), ({"gender": ""}, "gender"),
        ]
        for over, says in cases:
            self.assertContains(self.post_form(token, **over), says, status_code=400)
        self.assertFalse(StaffRegistration.objects.exists())

    def test_a_number_already_used_at_the_school_is_refused_without_naming_anyone(self):
        phone = fresh_phone()
        self.make_staff(phone=phone, name="Musa Ibrahim")
        response = self.post_form(self.shared_token(), phone=phone)
        self.assertContains(response, "already used by someone at this school", status_code=400)
        self.assertNotContains(response, "Musa Ibrahim", status_code=400)

    def test_a_registration_whose_code_is_never_entered_is_deleted_after_two_days(self):
        from datetime import timedelta

        from django.utils import timezone

        token = self.shared_token()
        self.post_form(token)
        StaffRegistration.objects.update(created_at=timezone.now() - timedelta(days=3))
        self.assertEqual(self.api("get").json()["waitingForCode"], 0)
        self.assertFalse(StaffRegistration.objects.exists())

    def test_registering_twice_waits_for_the_first_decision(self):
        self.registered()
        again = self.post_form(self.shared_token())
        self.assertContains(again, "already registered", status_code=400)

    def test_the_code_page_needs_the_same_browser_and_a_code_can_be_asked_for_again(self):
        token = self.shared_token()
        self.post_form(token)
        stranger = self.client_class()
        self.assertEqual(stranger.get(f"/join/{token}/code/", **self.host).status_code, 404)
        reg = StaffRegistration.objects.get()
        reg.code_sent_at = reg.code_sent_at.replace(year=2020)
        reg.save()
        first = self.code_from_mail()
        response = self.client.post(f"/join/{token}/code/", {"resend": "1"}, **self.host)
        self.assertContains(response, "new code")
        second = self.code_from_mail()
        if first != second:
            self.assertContains(self.enter_code(token, first), "not right", status_code=400)
        self.assertContains(self.enter_code(token, second), "Registration sent")

    def test_guessing_the_code_or_emailing_someone_over_and_over_is_capped(self):
        token = self.shared_token()
        self.post_form(token)
        reg = StaffRegistration.objects.get()
        wrong = "000000" if self.code_from_mail() != "000000" else "111111"
        for _ in range(5):
            self.assertContains(self.enter_code(token, wrong), "not right", status_code=400)
        # Five tries at one code, then even the right code needs a new one.
        self.assertContains(self.enter_code(token, self.code_from_mail()), "Too many wrong codes", status_code=400)

        def ask_again(how):
            StaffRegistration.objects.filter(id=reg.id).update(code_sent_at=reg.code_sent_at.replace(year=2020))
            if how == "resend":
                return self.client.post(f"/join/{token}/code/", {"resend": "1"}, **self.host)
            return self.post_form(token)  # filling the form in again sends a code too

        sent = len(mail.outbox)
        for how in ("resend", "form", "resend", "form"):  # codes 2 to 5
            self.assertIn(ask_again(how).status_code, (200, 302))
        self.assertEqual(len(mail.outbox), sent + 4)
        self.assertContains(ask_again("resend"), "cannot send any more codes", status_code=400)
        self.assertContains(ask_again("form"), "cannot send any more codes", status_code=400)
        self.assertEqual(len(mail.outbox), sent + 4)
        # The fifth code still works, and nothing was sent to the owner before it.
        self.assertFalse(SyncRecord.objects.filter(entity_type="staff_proposal").exists())
        self.assertContains(self.enter_code(token, self.code_from_mail()), "Registration sent")


class DecisionTests(JoinTestCase):
    def test_approving_makes_their_login_with_their_own_password_and_fills_their_file(self):
        proposal_id = self.registered()
        mail.outbox.clear()
        refused = self.approve(self.owner, proposal_id)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Choose the role", refused.json()["message"])

        with self.captureOnCommitCallbacks(execute=True):
            response = self.approve(self.owner, proposal_id, {"systemRole": "teacher"})
        self.assertEqual(response.status_code, 200, response.json())
        staff_id = response.json()["staffId"]
        user = User.objects.get(email="hauwa@mail.ng")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(user.must_change_password)
        self.assertIsNotNone(user.email_verified_at)
        membership = Membership.objects.get(user=user, school=self.school)
        self.assertEqual(membership.role, "teacher")
        self.assertTrue(StaffLink.objects.filter(staff_id=staff_id, membership=membership).exists())

        profile = self.profile(staff_id)
        self.assertEqual(profile["linkedMembershipId"], str(membership.id))
        self.assertEqual(profile["onboardingStatus"], "reviewed")
        self.assertEqual((profile["personal"]["gender"], profile["personal"]["stateOfOrigin"]), ("Female", "Kaduna"))
        self.assertEqual(profile["payment"]["accountNumber"], "0123456789")
        self.assertEqual(profile["academics"][0]["institution"], "Ahmadu Bello University")
        reg = StaffRegistration.objects.get()
        self.assertEqual((reg.status, reg.password_hash, reg.details), ("approved", "", {}))

        self.assertEqual(len(mail.outbox), 1, [m.subject for m in mail.outbox])  # no phone-number login email
        self.assertIn("approved your registration", mail.outbox[0].body)
        self.assertIn("the password you chose", mail.outbox[0].body)
        self.assertNotIn(PASSWORD, mail.outbox[0].body)
        self.client.force_authenticate(None)
        signed_in = self.client.post("/api/v1/auth/token/", {"email": "hauwa@mail.ng", "password": PASSWORD},
                                     format="json")
        self.assertEqual(signed_in.status_code, 200, signed_in.content[:300])

    def test_an_existing_skulgen_account_is_linked_and_keeps_its_password(self):
        User.objects.create_user("hauwa@mail.ng", "my-parent-password-1")
        proposal_id = self.registered()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.approve(self.owner, proposal_id, {"systemRole": "teacher"}).status_code, 200)
        user = User.objects.get(email="hauwa@mail.ng")
        self.assertTrue(user.check_password("my-parent-password-1"))
        self.assertIn("your existing SkulGen password", mail.outbox[-1].body)

    def test_declining_wipes_what_they_entered_and_tells_them(self):
        phone = fresh_phone()
        proposal_id = self.registered(phone=phone)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.reject(self.owner, proposal_id, "Not the person we hired").status_code, 200)
        reg = StaffRegistration.objects.get()
        self.assertEqual((reg.status, reg.password_hash, reg.details), ("declined", "", {}))
        self.assertEqual(SyncRecord.objects.get(entity_type="staff_proposal", entity_id=proposal_id).payload["details"], {})
        self.assertIn("did not approve", mail.outbox[-1].body)
        self.assertNotIn("Not the person we hired", mail.outbox[-1].body)
        self.assertFalse(User.objects.filter(email="hauwa@mail.ng").exists())
        # Their numbers are free again: they can register once more.
        self.assertEqual(self.post_form(self.shared_token(), phone=phone).status_code, 302)

    def test_someone_the_owner_authorised_approves_only_the_roles_they_may(self):
        proposal_id = self.registered()
        approver = self.members["administrator"]
        self.assign_approver(approver)
        self.assertIn("Only the owner", self.approve(approver, proposal_id, {"systemRole": "accountant"}).json()["message"])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.approve(approver, proposal_id, {"systemRole": "teacher"}).status_code, 200)

    def test_whoever_sent_the_link_cannot_approve_the_person_they_invited(self):
        token = self.shared_token(who=self.members["principal"])
        self.post_form(token)
        self.enter_code(token, self.code_from_mail())
        proposal_id = StaffRegistration.objects.get().proposal_id
        response = self.approve(self.members["principal"], proposal_id, {"systemRole": "teacher"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("someone else must decide", response.json()["message"])
