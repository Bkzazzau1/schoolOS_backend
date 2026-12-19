"""Which schools and people a campaign reaches, and how each can be reached."""

from django.test import TestCase

from apps.billing.models import OrganizationSubscription
from apps.invitations.models import StaffLink
from apps.schools.places import guess_state, lga_key, set_place
from apps.staff.constants import DIRECTORY
from apps.sync import records
from apps.transferverify.models import (
    AssociationMembershipStatus,
    AssociationStatus,
    SchoolAssociationMembership,
    SchoolProprietorAssociation,
)

from .. import audience
from . import helpers


class PlacesTests(TestCase):
    def test_a_location_naming_one_state_gives_that_state(self):
        self.assertEqual(guess_state("No 4 Ahmadu Bello Way, Kaduna"), "kaduna")
        self.assertEqual(guess_state("Wuse 2, Abuja"), "fct")
        self.assertEqual(guess_state("Uyo, Akwa Ibom State"), "akwa_ibom")
        self.assertEqual(guess_state("Minna, Niger State, Nigeria"), "niger")

    def test_no_state_or_two_states_gives_nothing(self):
        self.assertEqual(guess_state("Main campus"), "")
        self.assertEqual(guess_state("Kano Road, Kaduna"), "")
        self.assertEqual(guess_state("Nigeria"), "")

    def test_lga_spellings_group_together(self):
        self.assertEqual(lga_key("Ifako-Ijaiye"), lga_key("ifako ijaiye"))

    def test_set_place_refuses_a_state_not_on_the_list(self):
        school, _ = helpers.school()
        with self.assertRaises(ValueError):
            set_place(school, state="atlantis", lga="x")
        set_place(school, state="kano", lga="  Nassarawa   GRA ")
        school.refresh_from_db()
        self.assertEqual((school.state, school.lga), ("kano", "Nassarawa GRA"))


class SchoolsTests(TestCase):
    def setUp(self):
        self.kaduna_north, _ = helpers.school("Kaduna North Academy", state="kaduna", lga="Kaduna North")
        self.kaduna_south, _ = helpers.school("Kaduna South College", state="kaduna", lga="Kaduna South")
        self.kano, _ = helpers.school("Kano Primary", state="kano", lga="Nassarawa", school_type="primary")

    def names(self, campaign):
        return {s.name for s in audience.matching_schools(campaign)}

    def test_every_school(self):
        self.assertEqual(len(self.names(helpers.campaign(school_scope="all"))), 3)

    def test_by_state_and_lga_spelled_differently(self):
        by_state = helpers.campaign(school_scope="filtered", states=["kaduna"])
        self.assertEqual(self.names(by_state), {"Kaduna North Academy", "Kaduna South College"})
        by_lga = helpers.campaign(school_scope="filtered", states=["kaduna"], lgas=["kaduna  NORTH"])
        self.assertEqual(self.names(by_lga), {"Kaduna North Academy"})

    def test_by_school_type(self):
        self.assertEqual(self.names(helpers.campaign(school_scope="filtered", school_types=["primary"])), {"Kano Primary"})

    def test_by_plan_status(self):
        OrganizationSubscription.objects.filter(organization=self.kano.organization).update(status="past_due")
        campaign = helpers.campaign(school_scope="filtered", plan_statuses=["past_due"])
        self.assertEqual(self.names(campaign), {"Kano Primary"})

    def test_by_union_includes_its_chapters_and_only_active_members(self):
        union = SchoolProprietorAssociation.objects.create(name="NAPPS", status=AssociationStatus.ACTIVE)
        chapter = SchoolProprietorAssociation.objects.create(name="NAPPS Kaduna", status=AssociationStatus.ACTIVE, parent=union)
        owner = self.kaduna_north.memberships.get(role="proprietor")
        SchoolAssociationMembership.objects.create(
            association=chapter, school=self.kaduna_north, requested_by=owner, status=AssociationMembershipStatus.ACTIVE
        )
        SchoolAssociationMembership.objects.create(
            association=union, school=self.kano, requested_by=self.kano.memberships.get(role="proprietor"),
            status=AssociationMembershipStatus.PENDING,
        )
        campaign = helpers.campaign(school_scope="filtered", unions=[union])
        self.assertEqual(self.names(campaign), {"Kaduna North Academy"})
        member = self.kaduna_north.memberships.get(role="proprietor")
        self.assertTrue(audience.is_for(campaign, member))
        self.assertFalse(audience.is_for(campaign, self.kano.memberships.get(role="proprietor")))

    def test_schools_picked_by_hand(self):
        campaign = helpers.campaign(school_scope="chosen", schools=[self.kano])
        self.assertEqual(self.names(campaign), {"Kano Primary"})

    def test_an_inactive_school_is_never_reached(self):
        self.kano.is_active = False
        self.kano.save(update_fields=["is_active"])
        self.assertNotIn("Kano Primary", self.names(helpers.campaign()))

    def test_is_for_agrees_with_matching_schools(self):
        campaign = helpers.campaign(school_scope="filtered", states=["kaduna"], lgas=["kaduna south"])
        for school in (self.kaduna_north, self.kaduna_south, self.kano):
            owner = school.memberships.get(role="proprietor")
            self.assertEqual(audience.is_for(campaign, owner), school.name in self.names(campaign), school.name)


class PeopleTests(TestCase):
    def setUp(self):
        self.school, self.owner = helpers.school(owner_phone="08030000001")
        self.teacher = helpers.member(self.school, "teacher")
        self.parent = helpers.member(self.school, "parent", parent_phone="08030000002")
        self.student = helpers.member(self.school, "student", email="s1@students.skulgen.invalid")

    def test_groups_pick_roles(self):
        campaign = helpers.campaign(audience_groups=["owners", "parents"])
        roles = {m.role for m in audience.memberships(campaign)}
        self.assertEqual(roles, {"proprietor", "parent"})

    def test_stand_in_emails_are_not_emailed_and_phones_come_from_the_best_place(self):
        folks = {p.user.id: p for p in audience.people(audience.memberships(helpers.campaign()))}
        self.assertEqual(folks[self.owner.user_id].phone, "2348030000001")
        self.assertEqual(folks[self.parent.user_id].phone, "2348030000002")
        self.assertEqual(folks[self.parent.user_id].email, "")
        self.assertEqual(folks[self.student.user_id].email, "")
        self.assertEqual(folks[self.teacher.user_id].phone, "")

    def test_a_staff_members_phone_comes_from_their_staff_record(self):
        StaffLink.objects.create(school=self.school, staff_id="staff-1", membership=self.teacher)
        records.write(self.school, DIRECTORY, "staff-1", {"name": "Musa", "phone": "0803 000 0003"})
        folks = {p.user.id: p for p in audience.people(audience.memberships(helpers.campaign()))}
        self.assertEqual(folks[self.teacher.user_id].phone, "2348030000003")

    def test_their_own_number_wins_over_the_schools(self):
        self.parent.user.phone = "08030000009"
        self.parent.user.save(update_fields=["phone"])
        folks = {p.user.id: p for p in audience.people(audience.memberships(helpers.campaign()))}
        self.assertEqual(folks[self.parent.user_id].phone, "2348030000009")

    def test_someone_in_two_schools_is_one_person(self):
        other, _ = helpers.school("Second School")
        from apps.schools.models import Membership

        Membership.objects.create(user=self.teacher.user, school=other, role="teacher")
        campaign = helpers.campaign(audience_groups=["staff"])
        self.assertEqual(len(audience.memberships(campaign)), 2)
        self.assertEqual(len(audience.people(audience.memberships(campaign))), 1)

    def test_reach_counts_people_who_turned_marketing_off(self):
        self.owner.user.marketing_emails = False
        self.owner.user.save(update_fields=["marketing_emails"])
        reach = audience.reach_summary(helpers.campaign(by_email=True, by_sms=True, sms_text="Hi"))
        self.assertEqual(reach["schools"], 1)
        self.assertEqual(reach["people"], 4)
        self.assertEqual(reach["emails"], 1)  # the teacher; the owner turned it off
        self.assertEqual(reach["emailsOptedOut"], 1)
        self.assertEqual(reach["noEmail"], 2)
        self.assertEqual(reach["phones"], 2)
        self.assertEqual(reach["smsPages"], 1)
        service = audience.reach_summary(helpers.campaign(by_email=True, is_marketing=False))
        self.assertEqual(service["emails"], 2)

    def test_deleted_or_inactive_people_are_not_reached(self):
        self.teacher.user.is_active = False
        self.teacher.user.save(update_fields=["is_active"])
        self.parent.is_active = False
        self.parent.save(update_fields=["is_active"])
        roles = {m.role for m in audience.memberships(helpers.campaign())}
        self.assertEqual(roles, {"proprietor", "student"})

    def test_sms_pages(self):
        self.assertEqual(audience.sms_pages(""), 0)
        self.assertEqual(audience.sms_pages("x" * 160), 1)
        self.assertEqual(audience.sms_pages("x" * 161), 2)
        self.assertEqual(audience.sms_pages("x" * 307), 3)
