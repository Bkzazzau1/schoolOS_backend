"""Staff clocking in and out from their own phone: whose record it is, what
the server stamps on it, and who gets to read it."""

from datetime import timedelta, timezone as dt_timezone

from django.utils import timezone

from apps.staff.tests.helpers import StaffTestCase

from ..staff_clock import CLOCKING_ROLES, DAY, PLACE

# The school gate, and two phones: one in the car park, one across town.
GATE = {"lat": 10.5105, "lng": 7.4165}
CAR_PARK = {"lat": 10.5109, "lng": 7.4168, "accuracyM": 12}
ACROSS_TOWN = {"lat": 10.5500, "lng": 7.4500, "accuracyM": 20}


def stamp(moment):
    return moment.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")


class StaffClockCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = self.members["teacher"]
        self.now = timezone.now()
        self.today = self.now.date().isoformat()

    def record_id(self, who, day=None):
        return f"{who.id}_{day or self.today}"

    def arrive(self, who=None, *, at=None, day=None, entity_id=None, **over):
        who = who or self.teacher
        payload = {"date": day or self.today, "inAt": stamp(at or self.now), "inVerifiedBy": "biometric", **over}
        return self.push(DAY, entity_id or self.record_id(who, day), payload, who=who)

    def leave(self, who=None, *, at=None, **over):
        who = who or self.teacher
        record = self.stored(DAY, self.record_id(who))
        payload = {**record.payload, "outAt": stamp(at or self.now + timedelta(seconds=30)), "outVerifiedBy": "biometric", **over}
        return self.push(DAY, self.record_id(who), payload, who=who, operation="update", base_version=record.version)

    def day_of(self, who=None):
        return self.stored(DAY, self.record_id(who or self.teacher)).payload

    def set_place(self, who=None, **over):
        payload = {"id": "school", **GATE, "radiusM": 200, "resumesAt": "07:30", **over}
        return self.push(PLACE, "school", payload, who=who or self.members["administrator"])


class ClockingInTests(StaffClockCase):
    def test_every_kind_of_staff_can_clock_in_and_the_server_says_who_and_when(self):
        for role in sorted(CLOCKING_ROLES):
            self.ok(self.arrive(self.members[role]))
            day = self.day_of(self.members[role])
            self.assertEqual((day["membershipId"], day["role"], day["date"]), (str(self.members[role].id), role, self.today))
            self.assertEqual(day["name"], role)  # from the account, never from the phone
            self.assertTrue(day["inReceivedAt"])
            self.assertFalse(day["inSentLate"])
            self.assertNotIn("outAt", day)

    def test_the_owner_parents_and_students_do_not_clock_in(self):
        for role in ("proprietor", "parent", "student", "alumni"):
            self.rejected(self.arrive(self.members[role]), "role may not")

    def test_nobody_can_clock_in_for_somebody_else(self):
        other = self.members["driver"]
        self.rejected(self.arrive(self.teacher, entity_id=self.record_id(other)), "only clock yourself in")
        # Nor rename themselves, or claim another membership, through the payload.
        self.ok(self.arrive(self.teacher, name="The Principal", membershipId=str(other.id), role="principal"))
        day = self.day_of()
        self.assertEqual((day["name"], day["membershipId"], day["role"]), ("teacher", str(self.teacher.id), "teacher"))

    def test_the_phone_must_have_confirmed_who_is_holding_it(self):
        self.rejected(self.arrive(inVerifiedBy=""), "fingerprint or screen lock")
        self.rejected(self.arrive(inVerifiedBy="trust-me"), "fingerprint or screen lock")
        self.ok(self.arrive(inVerifiedBy="device_lock"))
        self.assertEqual(self.day_of()["inVerifiedBy"], "device_lock")

    def test_a_clock_in_from_the_website_is_accepted_and_recorded_as_such(self):
        self.ok(self.arrive(inVerifiedBy="web"))
        self.assertEqual(self.day_of()["inVerifiedBy"], "web")

    def test_a_phone_with_its_clock_set_ahead_is_refused_not_believed(self):
        self.rejected(self.arrive(at=self.now + timedelta(hours=2)), "clock is ahead")

    def test_a_clock_in_made_offline_keeps_the_phones_time_and_is_marked_as_sent_late(self):
        self.ok(self.arrive(at=self.now - timedelta(hours=3)))
        day = self.day_of()
        self.assertTrue(day["inSentLate"])
        self.assertEqual(day["inAt"], stamp(self.now - timedelta(hours=3)))

    def test_a_day_from_long_ago_or_a_time_without_a_zone_is_refused(self):
        long_ago = (self.now - timedelta(days=40)).date().isoformat()
        self.rejected(self.arrive(day=long_ago, at=self.now - timedelta(days=40)), "too long ago")
        self.rejected(self.arrive(inAt="2026-09-14T07:30:00"), "time zone")
        self.rejected(self.arrive(inAt="breakfast"), "not a time")
        self.rejected(self.arrive(day="today", entity_id=f"{self.teacher.id}_today"), "date must be a day")

    def test_clocking_in_twice_for_one_day_does_not_make_a_second_record(self):
        self.ok(self.arrive())
        self.assertEqual(self.arrive(at=self.now + timedelta(seconds=5)).status_code, 409)


class ClockingOutTests(StaffClockCase):
    def test_clocking_out_adds_the_departure_and_leaves_the_arrival_exactly_as_it_was(self):
        self.ok(self.arrive())
        arrived = self.day_of()
        # The phone tries to move its arrival earlier while clocking out.
        self.ok(self.leave(inAt=stamp(self.now - timedelta(hours=2)), inVerifiedBy="device_lock", name="Somebody"))
        day = self.day_of()
        self.assertEqual({k: day[k] for k in arrived}, arrived)
        self.assertEqual(day["outAt"], stamp(self.now + timedelta(seconds=30)))
        self.assertEqual(day["outVerifiedBy"], "biometric")

    def test_a_departure_cannot_be_changed_or_come_before_the_arrival(self):
        self.ok(self.arrive())
        self.rejected(self.leave(at=self.now - timedelta(hours=1)), "must come after")
        self.rejected(self.leave(outVerifiedBy=""), "fingerprint or screen lock")
        self.ok(self.leave())
        self.rejected(self.leave(at=self.now + timedelta(seconds=90)), "already clocked out")

    def test_a_whole_day_worked_offline_arrives_as_one_record_with_both_times(self):
        morning, evening = self.now - timedelta(hours=8), self.now - timedelta(minutes=30)
        self.ok(self.arrive(at=morning, outAt=stamp(evening), outVerifiedBy="device_lock"))
        day = self.day_of()
        self.assertEqual((day["inAt"], day["outAt"]), (stamp(morning), stamp(evening)))
        self.assertTrue(day["inSentLate"] and day["outSentLate"])
        self.rejected(self.arrive(self.members["driver"], at=evening, outAt=stamp(morning), outVerifiedBy="biometric"),
                      "must come after")

    def test_a_record_cannot_be_deleted_by_anyone(self):
        self.ok(self.arrive())
        for who in (self.teacher, self.members["administrator"]):
            response = self.push(DAY, self.record_id(self.teacher), who=who, operation="delete")
            self.assertEqual(response.status_code, 422)
        self.assertFalse(self.stored(DAY, self.record_id(self.teacher)).deleted)

    def test_a_manager_cannot_clock_another_person_out(self):
        self.ok(self.arrive())
        record = self.stored(DAY, self.record_id(self.teacher))
        response = self.push(DAY, self.record_id(self.teacher),
                             {**record.payload, "outAt": stamp(self.now + timedelta(minutes=1)), "outVerifiedBy": "biometric"},
                             who=self.members["administrator"], operation="update", base_version=record.version)
        self.rejected(response, "only clock yourself in")


class PlaceTests(StaffClockCase):
    def test_only_the_owner_or_administrator_says_where_the_school_is(self):
        for role in ("principal", "teacher", "driver", "staff", "accountant", "parent"):
            self.rejected(self.set_place(self.members[role]), "role may not")
        self.ok(self.set_place())
        place = self.stored(PLACE, "school").payload
        self.assertEqual((place["lat"], place["lng"], place["radiusM"], place["resumesAt"]), (10.5105, 7.4165, 200, "07:30"))
        self.assertEqual(place["setByName"], "administrator")

    def test_a_place_that_makes_no_sense_is_refused(self):
        for over, said in (({"lat": 95}, "lat"), ({"lng": "7.4"}, "lng"), ({"radiusM": 5}, "radiusM"),
                           ({"radiusM": 9000}, "radiusM"), ({"resumesAt": "half seven"}, "resumesAt")):
            self.rejected(self.set_place(**over), said)
        response = self.push(PLACE, "annex", {"id": "annex", **GATE, "radiusM": 200}, who=self.members["administrator"])
        self.rejected(response, "one clock-in place")

    def test_the_server_works_out_how_far_the_phone_was_and_whether_that_is_at_school(self):
        self.ok(self.set_place())
        self.ok(self.arrive(inPlace=CAR_PARK, inAtSchool=False, inDistanceM=99999))
        day = self.day_of()
        self.assertTrue(day["inAtSchool"])
        self.assertLess(day["inDistanceM"], 100)

        driver = self.members["driver"]
        self.ok(self.arrive(driver, inPlace=ACROSS_TOWN, inAtSchool=True, inDistanceM=0))
        day = self.day_of(driver)
        self.assertFalse(day["inAtSchool"])
        self.assertGreater(day["inDistanceM"], 4000)

    def test_without_a_position_or_without_a_place_nothing_is_claimed_either_way(self):
        self.ok(self.arrive(inPlace=CAR_PARK))  # the school has set no place yet
        day = self.day_of()
        self.assertIsNone(day["inAtSchool"])
        self.assertEqual(day["inPlace"]["lat"], CAR_PARK["lat"])

        self.ok(self.set_place())
        staff = self.members["staff"]
        self.ok(self.arrive(staff))  # the phone gave no position
        self.assertIsNone(self.day_of(staff)["inAtSchool"])
        self.assertIsNone(self.day_of(staff)["inPlace"])
        self.rejected(self.arrive(self.members["driver"], inPlace={"lat": "north", "lng": 7}), "lat")


class WhoReadsTests(StaffClockCase):
    def pulled(self, who):
        self.client.force_authenticate(who.user)
        found = self.client.get("/api/v1/sync/pull/", {"school": str(self.school.id)}).json()["records"]
        return {(r["entityType"], r["entityId"]) for r in found}

    def test_staff_see_their_own_days_and_leadership_sees_everyones(self):
        self.ok(self.set_place())
        self.ok(self.arrive(self.teacher))
        self.ok(self.arrive(self.members["driver"]))
        mine, theirs = (DAY, self.record_id(self.teacher)), (DAY, self.record_id(self.members["driver"]))

        self.assertIn(mine, self.pulled(self.teacher))
        self.assertNotIn(theirs, self.pulled(self.teacher))
        for role in ("proprietor", "principal", "administrator"):
            self.assertLessEqual({mine, theirs}, self.pulled(self.members[role]), role)
        for role in ("parent", "student", "staff", "accountant"):
            self.assertFalse({mine, theirs} & self.pulled(self.members[role]), role)

    def test_staff_receive_the_schools_place_and_families_do_not(self):
        self.ok(self.set_place())
        for role in ("teacher", "driver", "staff", "principal"):
            self.assertIn((PLACE, "school"), self.pulled(self.members[role]), role)
        for role in ("parent", "student"):
            self.assertNotIn((PLACE, "school"), self.pulled(self.members[role]), role)


SCHOOL_ROUTER = {"bssid": "A4:91:B1:0C:22:FE", "name": "BrightGate Staff"}
HOME_ROUTER = {"bssid": "10:fe:ed:aa:bb:cc", "level": -48}


class SchoolWifiTests(StaffClockCase):
    def test_the_office_registers_the_schools_router_by_its_address(self):
        self.ok(self.set_place(wifi=[SCHOOL_ROUTER, {"bssid": "a4:91:b1:0c:22:fe", "name": "same router again"}]))
        self.assertEqual(self.stored(PLACE, "school").payload["wifi"], [{"bssid": "a4:91:b1:0c:22:fe", "name": "BrightGate Staff"}])
        self.rejected(self.push(PLACE, "school", {"id": "school", **GATE, "radiusM": 200, "wifi": [{"name": "BrightGate Staff"}]},
                                who=self.members["administrator"], operation="update", base_version=1), "router address")

    def test_staff_are_told_the_school_checks_wifi_but_not_which_router(self):
        self.ok(self.set_place(wifi=[SCHOOL_ROUTER]))

        def place_for(role):
            self.client.force_authenticate(self.members[role].user)
            found = self.client.get("/api/v1/sync/pull/", {"school": str(self.school.id)}).json()["records"]
            return next(r["payload"] for r in found if r["entityType"] == PLACE)

        for role in ("teacher", "driver"):
            self.assertNotIn("wifi", place_for(role))
            self.assertTrue(place_for(role)["checksWifi"])
        self.assertEqual(place_for("principal")["wifi"][0]["bssid"], "a4:91:b1:0c:22:fe")

    def test_the_server_says_whether_the_phone_could_hear_the_schools_router(self):
        self.ok(self.set_place(wifi=[SCHOOL_ROUTER]))
        self.ok(self.arrive(inWifiHeard=[HOME_ROUTER, {"bssid": "A4:91:B1:0C:22:FE", "level": -61}], inWifi="not_seen"))
        day = self.day_of()
        self.assertEqual((day["inWifi"], day["inWifiName"]), ("seen", "BrightGate Staff"))
        self.assertNotIn("inWifiHeard", day)  # what else was in range is nobody's business

        driver = self.members["driver"]
        self.ok(self.arrive(driver, inWifiHeard=[HOME_ROUTER], inWifi="seen", inWifiName="BrightGate Staff"))
        self.assertEqual((self.day_of(driver)["inWifi"], self.day_of(driver)["inWifiName"]), ("not_seen", ""))

    def test_a_phone_that_sends_no_wifi_reading_is_marked_not_checked_not_passed(self):
        self.ok(self.set_place(wifi=[SCHOOL_ROUTER]))
        self.ok(self.arrive())
        self.assertEqual(self.day_of()["inWifi"], "not_checked")

    def test_a_school_with_no_registered_wifi_claims_nothing_about_it(self):
        self.ok(self.set_place())
        self.ok(self.arrive(inWifiHeard=[HOME_ROUTER]))
        self.assertIsNone(self.day_of()["inWifi"])


class PhoneTests(StaffClockCase):
    def yesterday(self, who, device):
        when = self.now - timedelta(days=1)
        day = when.date().isoformat()
        self.ok(self.arrive(who, at=when, day=day, inDevice=device))

    def test_the_first_phone_a_person_uses_is_simply_their_phone(self):
        self.ok(self.arrive(inDevice="phone-amina"))
        day = self.day_of()
        self.assertEqual((day["inDevice"], day["inNewDevice"], day["inSharedWith"]), ("phone-amina", False, ""))

    def test_clocking_from_a_different_phone_than_last_time_is_written_on_the_record(self):
        self.yesterday(self.teacher, "phone-amina")
        self.ok(self.arrive(inDevice="phone-borrowed", inNewDevice=False))
        self.assertTrue(self.day_of()["inNewDevice"])

    def test_one_phone_clocking_for_two_people_names_the_other_person(self):
        self.ok(self.arrive(self.members["driver"], inDevice="phone-musa"))
        self.ok(self.arrive(self.teacher, inDevice="phone-musa", inSharedWith=""))
        self.assertEqual(self.day_of()["inSharedWith"], "driver")
        # Different phones on the same day are nobody's business.
        self.ok(self.arrive(self.members["staff"], inDevice="phone-own"))
        self.assertEqual(self.day_of(self.members["staff"])["inSharedWith"], "")

    def test_leaving_on_a_different_phone_than_arriving_is_flagged(self):
        self.ok(self.arrive(inDevice="phone-amina"))
        self.ok(self.leave(outDevice="phone-borrowed"))
        self.assertTrue(self.day_of()["outNewDevice"])

    def test_a_fake_location_app_is_written_down_whatever_position_it_gave(self):
        self.ok(self.set_place())
        self.ok(self.arrive(inPlace={**CAR_PARK, "mocked": True}, inMocked=False))
        day = self.day_of()
        self.assertTrue(day["inMocked"])
        self.assertTrue(day["inAtSchool"])  # the position says school; the flag says do not believe it
