"""A proprietors' union running its own affairs on the web: chapters under
chapters, the register of members, meetings and the notice board."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.errors import Rejected
from apps.staff.tests.helpers import StaffTestCase
from apps.transferverify import associations
from apps.transferverify.models import AssociationAdministrator, SchoolProprietorAssociation
from apps.unions import services
from apps.unions.models import UnionMeeting, UnionMember, UnionNotice

User = get_user_model()
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
NOT_CONNECTED = "apps.invitations.mail.NotConfiguredBackend"


class UnionCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.state = associations.create_association(name="NAPPS Kaduna State Chapter", level="State chapter")
        link, _ = associations.add_association_administrator(association_id=self.state.id, email="state@union.ng")
        self.state_admin = link.user
        self.zaria = associations.create_chapter(
            user=self.state_admin, parent_id=self.state.id, name="NAPPS Zaria Chapter",
            level="Local government chapter", geographic_scope="Zaria",
        )
        link, _ = associations.add_chapter_administrator(
            user=self.state_admin, association_id=self.zaria.id, email="zaria@union.ng"
        )
        self.zaria_admin = link.user
        self.elsewhere = associations.create_association(name="Somebody Else's Union")
        for user in (self.state_admin, self.zaria_admin):
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])

    def url(self, name, chapter):
        return reverse(f"console:{name}", args=[chapter.id])

    def member(self, chapter=None, by=None, **fields):
        payload = {"full_name": "Hajiya Amina Bello", "phone": "08031234567", "email": "amina@school.ng",
                   "school_name": "Bright Stars Academy", "position": "Member", **fields}
        chapter = chapter or self.zaria
        return services.register_member(user=by or self.state_admin, association_id=chapter.id, payload=payload)


class ChapterTests(UnionCase):
    def test_whoever_runs_a_chapter_runs_everything_under_it_and_nothing_above_or_beside(self):
        ward = associations.create_chapter(user=self.zaria_admin, parent_id=self.zaria.id, name="Sabon Gari Zone")
        self.assertEqual({c.name for c in associations.administered_associations(self.state_admin)},
                         {"NAPPS Kaduna State Chapter", "NAPPS Zaria Chapter", "Sabon Gari Zone"})
        self.assertEqual({c.name for c in associations.administered_associations(self.zaria_admin)},
                         {"NAPPS Zaria Chapter", "Sabon Gari Zone"})
        self.assertEqual([a.name for a in ward.ancestors()], ["NAPPS Zaria Chapter", "NAPPS Kaduna State Chapter"])

        self.client.force_login(self.zaria_admin)
        self.assertEqual(self.client.get(self.url("union_members", ward)).status_code, 200)
        self.assertEqual(self.client.get(self.url("union_members", self.state)).status_code, 403)
        self.assertEqual(self.client.get(self.url("union_members", self.elsewhere)).status_code, 403)
        with self.assertRaises(Rejected):
            associations.create_chapter(user=self.zaria_admin, parent_id=self.state.id, name="Sneaked In")

    def test_a_school_in_a_local_chapter_shares_with_the_whole_state_but_not_while_suspended(self):
        row = associations.request_to_join(membership=self.owner, association_id=str(self.zaria.id))
        associations.approve_membership(user=self.state_admin, association_id=str(self.zaria.id), membership_id=str(row.id))
        self.assertEqual(associations.active_association_ids(self.school), {str(self.zaria.id), str(self.state.id)})

        associations.set_association_status(association_id=self.state.id, status="suspended")
        self.assertEqual(associations.active_association_ids(self.school), {str(self.zaria.id)})

    def test_chapters_are_added_renamed_and_given_their_own_sign_in_from_the_page(self):
        self.client.force_login(self.state_admin)
        page = self.url("union_chapters", self.state)
        self.client.post(page, {"action": "create", "chapter_id": self.zaria.id, "name": "Samaru Zone", "level": "Zone"})
        zone = SchoolProprietorAssociation.objects.get(name="Samaru Zone")
        self.assertEqual(zone.parent_id, self.zaria.id)

        self.client.post(page, {"action": "update", "chapter_id": zone.id, "name": "Samaru and Bomo Zone", "level": "Zone"})
        zone.refresh_from_db()
        self.assertEqual(zone.name, "Samaru and Bomo Zone")

        shown = self.client.post(page, {"action": "add_admin", "chapter_id": zone.id, "email": "zone@union.ng",
                                        "full_name": "Zone Secretary"}, follow=True)
        self.assertContains(shown, "shown only once")
        self.assertTrue(AssociationAdministrator.objects.filter(association=zone, user__email="zone@union.ng").exists())
        body = self.client.get(page).content.decode()
        for name in ("NAPPS Kaduna State Chapter", "NAPPS Zaria Chapter", "Samaru and Bomo Zone"):
            self.assertIn(name, body)

    def test_only_an_empty_chapter_can_be_deleted_and_nobody_removes_themselves(self):
        self.client.force_login(self.state_admin)
        page = self.url("union_chapters", self.state)
        self.member()
        refused = self.client.post(page, {"action": "delete", "chapter_id": self.zaria.id}, follow=True)
        self.assertContains(refused, "Suspend it instead")
        self.assertTrue(SchoolProprietorAssociation.objects.filter(id=self.zaria.id).exists())

        UnionMember.objects.all().delete()
        self.client.post(page, {"action": "delete", "chapter_id": self.zaria.id})
        self.assertFalse(SchoolProprietorAssociation.objects.filter(id=self.zaria.id).exists())

        own = AssociationAdministrator.objects.get(association=self.state, user=self.state_admin)
        refused = self.client.post(page, {"action": "remove_admin", "administrator_id": own.id}, follow=True)
        self.assertContains(refused, "cannot remove yourself")
        own.refresh_from_db()
        self.assertTrue(own.is_active)

    def test_a_chapter_beside_this_one_cannot_be_touched_through_its_page(self):
        self.client.force_login(self.zaria_admin)
        page = self.url("union_chapters", self.zaria)
        refused = self.client.post(page, {"action": "update", "chapter_id": self.state.id, "name": "Taken Over"}, follow=True)
        self.assertContains(refused, "not under this one")
        self.state.refresh_from_db()
        self.assertEqual(self.state.name, "NAPPS Kaduna State Chapter")

    def test_staff_can_rename_and_delete_a_union_set_up_by_mistake(self):
        staff = User.objects.create_user("ops@skulgen.com", "a-long-test-password-1", is_staff=True)
        self.client.force_login(staff)
        page = reverse("console:unions")
        self.client.post(page, {"action": "update", "association_id": self.elsewhere.id, "name": "Renamed Union"})
        self.elsewhere.refresh_from_db()
        self.assertEqual(self.elsewhere.name, "Renamed Union")
        self.client.post(page, {"action": "delete", "association_id": self.elsewhere.id})
        self.assertFalse(SchoolProprietorAssociation.objects.filter(id=self.elsewhere.id).exists())
        refused = self.client.post(page, {"action": "delete", "association_id": self.state.id}, follow=True)
        self.assertContains(refused, "chapters under it")


class RegisterTests(UnionCase):
    def test_members_get_the_chapters_own_running_number(self):
        first = self.member()
        second = self.member(full_name="Mallam Sani Yusuf", phone="08039998888", email="")
        other = self.member(chapter=self.state, full_name="Dr Grace Okon", phone="08035550000", email="grace@school.ng")
        self.assertEqual((first.number, second.number, other.number), (1, 2, 1))

    def test_the_same_phone_or_email_is_not_registered_twice_in_one_chapter(self):
        self.member()
        with self.assertRaisesMessage(Rejected, "already registered"):
            self.member(full_name="Somebody Else", email="other@school.ng")
        with self.assertRaisesMessage(Rejected, "already registered"):
            self.member(full_name="Somebody Else", phone="08030000000", email="AMINA@school.ng")
        self.member(chapter=self.state)  # a different chapter keeps its own register

    def test_a_name_is_required_and_a_bad_email_or_phone_is_refused(self):
        for bad in ({"full_name": " "}, {"email": "not-an-email"}, {"phone": "12"}):
            with self.assertRaises(Rejected):
                self.member(**bad)
        self.assertEqual(UnionMember.objects.count(), 0)

    def test_the_page_registers_finds_changes_suspends_and_removes(self):
        self.client.force_login(self.zaria_admin)
        page = self.url("union_members", self.zaria)
        self.client.post(page, {"action": "register", "full_name": "Hajiya Amina Bello", "phone": "08031234567",
                                "school_name": "Bright Stars Academy", "position": "Chairman", "joined_on": "2024-01-15"},
                         follow=True)  # read the "registered" message so it is not carried to the next page
        member = UnionMember.objects.get()
        self.assertEqual((member.number, str(member.joined_on), member.position), (1, "2024-01-15", "Chairman"))
        self.member(full_name="Mallam Sani Yusuf", phone="08039998888", email="", school_name="Royal Kids School")

        found = self.client.get(page, {"q": "royal"}).content.decode()
        self.assertIn("Mallam Sani Yusuf", found)
        self.assertNotIn("Hajiya Amina Bello", found)

        self.client.post(page, {"action": "update", "member_id": member.id, "full_name": "Hajiya Amina B. Bello",
                                "phone": "08031234567", "position": "Chairman"})
        self.client.post(page, {"action": "suspended", "member_id": member.id}, follow=True)
        member.refresh_from_db()
        self.assertEqual((member.full_name, member.status), ("Hajiya Amina B. Bello", "suspended"))
        only_active = self.client.get(page, {"status": "active"}).content.decode()
        self.assertNotIn("Hajiya Amina B. Bello", only_active)

        self.client.post(page, {"action": "delete", "member_id": member.id})
        self.assertFalse(UnionMember.objects.filter(id=member.id).exists())

    def test_another_chapters_member_cannot_be_changed_from_this_page(self):
        theirs = self.member(chapter=self.state)
        self.client.force_login(self.zaria_admin)
        refused = self.client.post(self.url("union_members", self.zaria),
                                   {"action": "delete", "member_id": theirs.id}, follow=True)
        self.assertContains(refused, "not on this chapter")
        self.assertTrue(UnionMember.objects.filter(id=theirs.id).exists())


class MeetingTests(UnionCase):
    def test_a_meeting_is_scheduled_announced_held_with_its_decisions_and_kept(self):
        self.client.force_login(self.zaria_admin)
        page = self.url("union_meetings", self.zaria)
        day = (timezone.localdate() + timedelta(days=7)).isoformat()
        self.client.post(page, {"action": "schedule", "title": "Monthly general meeting", "date": day,
                                "time": "10:30", "venue": "Zaria Hotel", "agenda": "Dues\nTransferVerify"})
        meeting = UnionMeeting.objects.get()
        self.assertEqual(timezone.localtime(meeting.starts_at).strftime("%Y-%m-%d %H:%M"), f"{day} 10:30")
        self.assertContains(self.client.get(page), "Zaria Hotel")

        self.client.post(page, {"action": "announce", "meeting_id": meeting.id})
        notice = UnionNotice.objects.get()
        self.assertIn("Zaria Hotel", notice.body)
        self.assertIn("Dues", notice.body)

        self.client.post(page, {"action": "held", "meeting_id": meeting.id, "minutes": "Dues stay at N5,000."})
        meeting.refresh_from_db()
        self.assertEqual((meeting.status, meeting.minutes), ("held", "Dues stay at N5,000."))
        self.assertContains(self.client.get(page), "Dues stay at N5,000.")

    def test_a_meeting_needs_a_title_and_a_real_date_and_can_be_cancelled(self):
        with self.assertRaises(Rejected):
            services.schedule_meeting(user=self.zaria_admin, association_id=self.zaria.id,
                                      payload={"title": "No date", "date": "soon"})
        meeting = services.schedule_meeting(user=self.zaria_admin, association_id=self.zaria.id,
                                            payload={"title": "Emergency meeting", "date": "2027-01-10"})
        services.close_meeting(user=self.zaria_admin, association_id=self.zaria.id, meeting_id=meeting.id, outcome="cancelled")
        with self.assertRaises(Rejected):
            services.announce_meeting(user=self.zaria_admin, association_id=self.zaria.id, meeting_id=meeting.id)


class NoticeTests(UnionCase):
    def setUp(self):
        super().setUp()
        self.member(chapter=self.state, full_name="Dr Grace Okon", phone="08035550000", email="grace@school.ng")
        self.member(full_name="Hajiya Amina Bello", phone="08031234567", email="amina@school.ng")
        self.member(full_name="No Email", phone="08030001111", email="")
        gone = self.member(full_name="Left Already", phone="08030002222", email="left@school.ng")
        services.set_member_status(user=self.state_admin, association_id=self.zaria.id, member_id=gone.id, status="left")

    @override_settings(EMAIL_BACKEND=LOCMEM)
    def test_a_state_notice_reaches_active_members_of_every_chapter_under_it_by_blind_copy(self):
        notice = services.post_notice(user=self.state_admin, association_id=self.state.id,
                                      title="Annual conference", body="Holds on 5 March.")
        self.assertEqual((notice.emailed_to, notice.email_problem), (2, ""))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(sorted(mail.outbox[0].bcc), ["amina@school.ng", "grace@school.ng"])
        self.assertNotIn("amina@school.ng", mail.outbox[0].to)
        self.assertIn("Annual conference", mail.outbox[0].subject)

        self.client.force_login(self.zaria_admin)
        board = self.client.get(self.url("union_notices", self.zaria))
        self.assertContains(board, "Annual conference")
        self.assertContains(board, "from NAPPS Kaduna State Chapter")

    @override_settings(EMAIL_BACKEND=LOCMEM)
    def test_a_notice_kept_to_one_chapter_stays_there(self):
        notice = services.post_notice(user=self.state_admin, association_id=self.state.id, title="Exco only",
                                      body="State officers meet Friday.", include_sub_chapters=False)
        self.assertEqual(notice.emailed_to, 1)
        self.assertEqual(mail.outbox[0].bcc, ["grace@school.ng"])
        self.client.force_login(self.zaria_admin)
        self.assertNotContains(self.client.get(self.url("union_notices", self.zaria)), "Exco only")

    @override_settings(EMAIL_BACKEND=NOT_CONNECTED)
    def test_with_no_email_connected_the_notice_is_posted_and_says_plainly_it_was_not_emailed(self):
        self.client.force_login(self.state_admin)
        page = self.url("union_notices", self.state)
        self.assertContains(self.client.get(page), "Email sending is not connected")
        shown = self.client.post(page, {"action": "post", "title": "Dues reminder", "body": "Please pay.",
                                        "include_sub_chapters": "on"}, follow=True)
        notice = UnionNotice.objects.get()
        self.assertEqual(notice.emailed_to, 0)
        self.assertIn("not connected", notice.email_problem)
        self.assertContains(shown, "Not emailed")
        self.assertContains(shown, "Dues reminder")

    @override_settings(EMAIL_BACKEND=LOCMEM)
    def test_a_notice_needs_words_and_only_its_own_chapter_takes_it_down(self):
        with self.assertRaises(Rejected):
            services.post_notice(user=self.state_admin, association_id=self.state.id, title="", body="x")
        notice = services.post_notice(user=self.state_admin, association_id=self.state.id, title="From the state", body="Hello.")
        with self.assertRaises(Rejected):
            services.delete_notice(user=self.zaria_admin, association_id=self.zaria.id, notice_id=notice.id)
        services.delete_notice(user=self.state_admin, association_id=self.state.id, notice_id=notice.id)
        self.assertFalse(UnionNotice.objects.exists())
