"""Gate terminals: a machine calling in, whose punch it is, and what the app
is allowed to see and change. The terminal's side is the plain text a real
ZKTeco-compatible machine sends."""

from datetime import timedelta, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.schools.models import Membership, Role
from apps.staff.tests.helpers import PASSWORD, StaffTestCase
from apps.sync.models import SyncRecord

from .. import activation, services, store
from ..models import Punch, Terminal

SERIAL = "CKJF201260123"


class GateCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.members["administrator"]
        self.teacher = self.members["teacher"]
        self.zone = services.school_zone()
        # Half past seven this morning, school time - always in the past for the terminal.
        self.morning = (timezone.now().astimezone(self.zone) - timedelta(days=1)).replace(hour=7, minute=30, second=0, microsecond=0)
        self.day = self.morning.date().isoformat()

    def register(self, serial=SERIAL, name="Main gate", school=None):
        """SkulGen activating a terminal for a school, from its console."""
        return activation.activate_terminal(school=school or self.school, serial=serial, name=name)

    def numbers(self, school=None):
        return self.stored(store.NUMBERS, "school", school).payload

    def number_of(self, who):
        return next(item["number"] for item in self.numbers()["numbers"] if item["membershipId"] == str(who.id))

    def line(self, number, at, status=0, verify=1):
        return f"{number}\t{at:%Y-%m-%d %H:%M:%S}\t{status}\t{verify}\t0\t0"

    def upload(self, *lines, serial=SERIAL, stamp="9999"):
        self.client.force_authenticate(None)
        return self.client.post(
            f"/iclock/cdata?SN={serial}&table=ATTLOG&Stamp={stamp}", "\n".join(lines) + "\n", content_type="text/plain"
        )

    def gate_day(self, who=None, day=None):
        return self.stored(store.DAY, f"{(who or self.teacher).id}_{day or self.day}").payload

    def pull(self, who):
        self.client.force_authenticate(who.user)
        response = self.client.get(f"/api/v1/sync/pull/?school={self.school.id}&membership={who.id}&limit=500")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()


class ActivatingTests(GateCase):
    def test_skulgen_activates_a_terminal_and_everyone_on_staff_gets_a_number(self):
        self.assertEqual(self.register(" ckjf 201260123 "), SERIAL)
        self.assertEqual(Terminal.objects.get(serial=SERIAL).school, self.school)
        self.assertEqual(self.stored(store.TERMINAL, SERIAL).payload["name"], "Main gate")
        listed = self.numbers()["numbers"]
        self.assertEqual({item["role"] for item in listed}, {"administrator", "principal", "teacher", "accountant", "staff", "driver"})
        self.assertEqual(sorted(int(item["number"]) for item in listed), [1, 2, 3, 4, 5, 6])

    def test_nobody_at_the_school_can_add_change_or_remove_a_terminal_from_the_app(self):
        for role in ("proprietor", "administrator", "principal", "teacher"):
            who = self.members[role]
            self.rejected(self.push(store.TERMINAL, "ABCD1234", {"id": "ABCD1234", "name": "Gate"}, who=who), "role may not")
        self.register()
        record = self.stored(store.TERMINAL, SERIAL)
        for role in ("proprietor", "administrator"):
            who = self.members[role]
            self.rejected(self.push(store.TERMINAL, SERIAL, {"id": SERIAL, "name": "Back gate"}, who=who,
                                    operation="update", base_version=record.version), "role may not")
            self.rejected(self.push(store.TERMINAL, SERIAL, operation="delete", who=who), "role may not")
        self.assertEqual(Terminal.objects.count(), 1)

    def test_the_serial_is_letters_and_numbers_as_printed(self):
        for bad in ("AB", "AB-12345", "", "A" * 33):
            with self.assertRaisesMessage(activation.ActivationProblem, "serial number"):
                self.register(bad)

    def test_a_terminal_belongs_to_one_school_until_skulgen_deactivates_it(self):
        self.register()
        with self.assertRaisesMessage(activation.ActivationProblem, "active at BrightGate"):
            self.register(school=self.other_school)
        activation.deactivate_terminal(SERIAL)
        self.assertTrue(self.stored(store.TERMINAL, SERIAL).deleted)
        self.assertEqual(self.client.get(f"/iclock/cdata?SN={SERIAL}&options=all").status_code, 404)
        self.register(school=self.other_school)
        self.assertEqual(Terminal.objects.get(serial=SERIAL).school, self.other_school)
        with self.assertRaisesMessage(activation.ActivationProblem, "not active anywhere"):
            activation.deactivate_terminal("NOPE1234")

    def test_a_school_has_at_most_ten_terminals(self):
        for n in range(10):
            self.register(f"SERIAL{n:04d}")
        with self.assertRaisesMessage(activation.ActivationProblem, "already has 10"):
            self.register("SERIAL9999")
        self.register("SERIAL0003", name="Renamed")  # one already active can still be renamed


class TerminalCallingTests(GateCase):
    def setUp(self):
        super().setUp()
        self.register()
        self.mine = self.number_of(self.teacher)

    def test_a_terminal_nobody_registered_is_refused_and_nothing_is_kept(self):
        self.assertEqual(self.client.get("/iclock/cdata?SN=NOBODY123&options=all").status_code, 404)
        self.assertEqual(self.upload(self.line(1, self.morning), serial="NOBODY123").status_code, 404)
        self.assertEqual(self.client.get("/iclock/getrequest").status_code, 404)
        self.assertEqual(Punch.objects.count(), 0)

    def test_it_is_given_its_settings_and_is_marked_as_heard_from(self):
        response = self.client.get(f"/iclock/cdata?SN={SERIAL.lower()}&options=all&pushver=2.4.1")
        text = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(text.startswith(f"GET OPTION FROM: {SERIAL}\n"))
        self.assertIn("TimeZone=1\n", text)
        self.assertIn("Realtime=1", text)
        status = self.stored(store.STATUS, "school").payload
        self.assertTrue(status["terminals"][SERIAL]["lastHeardAt"])
        self.assertEqual(self.client.get(f"/iclock/getrequest?SN={SERIAL}").content, b"OK\n")
        self.assertEqual(self.client.post(f"/iclock/devicecmd?SN={SERIAL}", "ID=1&Return=0", content_type="text/plain").content, b"OK\n")

    def test_the_first_recognition_is_the_arrival_and_the_latest_the_departure(self):
        afternoon = self.morning.replace(hour=15, minute=40)
        response = self.upload(self.line(self.mine, self.morning), self.line(self.mine, self.morning.replace(hour=12), verify=15))
        self.assertEqual(response.content, b"OK: 2\n")
        self.upload(self.line(self.mine, afternoon, verify=2))
        day = self.gate_day()
        self.assertEqual((day["name"], day["role"], day["date"], day["punches"]), ("teacher", "teacher", self.day, 3))
        self.assertEqual((day["inBy"], day["outBy"], day["inTerminal"]), ("fingerprint", "card", "Main gate"))
        self.assertEqual(day["inAt"], self.morning.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"))
        self.assertEqual(day["outAt"], afternoon.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"))
        self.assertTrue(day["inSentLate"])  # yesterday's punch arriving today was kept on the machine
        self.assertEqual(Terminal.objects.get(serial=SERIAL).attlog_stamp, "9999")

    def test_a_finger_pressed_twice_is_one_arrival(self):
        self.upload(self.line(self.mine, self.morning), self.line(self.mine, self.morning + timedelta(seconds=20)))
        day = self.gate_day()
        self.assertEqual(day["punches"], 2)
        self.assertIsNone(day["outAt"])

    def test_the_same_upload_sent_again_changes_nothing(self):
        self.upload(self.line(self.mine, self.morning))
        version = self.stored(store.DAY, f"{self.teacher.id}_{self.day}").version
        self.assertEqual(self.upload(self.line(self.mine, self.morning)).content, b"OK: 1\n")
        self.assertEqual(Punch.objects.count(), 1)
        self.assertEqual(self.stored(store.DAY, f"{self.teacher.id}_{self.day}").version, version)

    def test_space_separated_lines_and_leading_zeros_are_understood_and_rubbish_is_skipped(self):
        response = self.upload(f"000{self.mine} {self.morning:%Y-%m-%d %H:%M:%S} 0 1", "rubbish", "x\tnot a time\t0\t1")
        self.assertEqual(response.content, b"OK: 3\n")
        self.assertEqual(Punch.objects.count(), 1)
        self.assertEqual(self.gate_day()["inBy"], "fingerprint")

    def test_a_punch_dated_in_the_future_is_not_believed_and_the_terminal_is_marked(self):
        self.upload(self.line(self.mine, timezone.now().astimezone(self.zone) + timedelta(hours=3)))
        self.assertEqual(Punch.objects.count(), 0)
        self.assertTrue(self.stored(store.STATUS, "school").payload["terminals"][SERIAL]["clockAhead"])

    def test_a_number_nobody_has_waits_and_is_matched_when_the_school_says_whose_it_is(self):
        self.upload(self.line(77, self.morning), self.line(77, self.morning.replace(hour=16)))
        status = self.stored(store.STATUS, "school").payload
        self.assertEqual([(row["number"], row["count"]) for row in status["unmatched"]], [("77", 2)])
        self.assertFalse(SyncRecord.objects.filter(entity_type=store.DAY).exists())
        driver = self.members["driver"]
        record = self.stored(store.NUMBERS, "school")
        self.ok(self.push(store.NUMBERS, "school", {"id": "school", "numbers": [{"membershipId": str(driver.id), "number": "077"}]},
                          who=self.admin, operation="update", base_version=record.version))
        self.assertEqual(self.number_of(driver), "77")
        self.assertEqual(self.gate_day(driver)["punches"], 2)
        self.assertEqual(self.stored(store.STATUS, "school").payload["unmatched"], [])

    def test_a_matched_punch_never_moves_to_whoever_gets_the_number_next(self):
        self.upload(self.line(self.mine, self.morning))
        driver, record = self.members["driver"], self.stored(store.NUMBERS, "school")
        swap = [{"membershipId": str(self.teacher.id), "number": "500"}, {"membershipId": str(driver.id), "number": self.mine}]
        self.ok(self.push(store.NUMBERS, "school", {"id": "school", "numbers": swap}, who=self.admin, operation="update", base_version=record.version))
        self.assertEqual(self.gate_day()["punches"], 1)
        self.assertFalse(SyncRecord.objects.filter(entity_type=store.DAY, entity_id__startswith=str(driver.id)).exists())

    def test_a_terminal_cannot_write_into_another_school(self):
        self.register("OTHER12345", school=self.other_school)
        self.upload(self.line(self.mine, self.morning), serial="OTHER12345")
        self.assertFalse(SyncRecord.objects.filter(entity_type=store.DAY).exists())
        self.assertEqual(Punch.objects.get().membership, None)


class NumbersTests(GateCase):
    def setUp(self):
        super().setUp()
        self.register()

    def change(self, wanted, who=None):
        record = self.stored(store.NUMBERS, "school")
        return self.push(store.NUMBERS, "school", {"id": "school", "numbers": wanted}, who=who or self.admin,
                         operation="update", base_version=record.version)

    def test_two_people_cannot_share_a_number(self):
        taken = self.number_of(self.members["driver"])
        self.rejected(self.change([{"membershipId": str(self.teacher.id), "number": taken}]), "given to both")
        for bad in ("0", "abc", "", "1234567890", None, True):
            self.rejected(self.change([{"membershipId": str(self.teacher.id), "number": bad}]), "1 to 9 digits")

    def test_only_the_owner_or_administrator_changes_numbers(self):
        self.rejected(self.change([{"membershipId": str(self.teacher.id), "number": "90"}], who=self.members["principal"]), "role may not")
        self.rejected(self.change([{"membershipId": str(self.teacher.id), "number": "90"}], who=self.teacher), "role may not")

    def test_new_staff_get_the_next_number_and_a_leavers_number_is_not_handed_out_again(self):
        driver = self.members["driver"]
        self.ok(self.change([{"membershipId": str(driver.id), "number": "40"}]))
        driver.is_active = False
        driver.save()
        self.assertNotIn(str(driver.id), [item["membershipId"] for item in self.numbers()["numbers"]])
        hired = Membership.objects.create(
            user=get_user_model().objects.create_user("new@school.ng", PASSWORD), school=self.school, role=Role.TEACHER
        )
        self.assertEqual(self.number_of(hired), "41")

    def test_a_school_without_terminals_has_no_numbers_list(self):
        Membership.objects.create(
            user=get_user_model().objects.create_user("new@other.ng", PASSWORD), school=self.other_school, role=Role.TEACHER
        )
        self.assertFalse(SyncRecord.objects.filter(school=self.other_school, entity_type=store.NUMBERS).exists())


class WhoSeesWhatTests(GateCase):
    def setUp(self):
        super().setUp()
        self.register()
        self.upload(self.line(self.number_of(self.teacher), self.morning), self.line(999, self.morning))

    def of(self, who, entity_type):
        return [item for item in self.pull(who)["records"] if item["entityType"] == entity_type]

    def test_staff_see_their_own_gate_day_and_only_their_own_number(self):
        self.assertEqual(len(self.of(self.teacher, store.DAY)), 1)
        own = self.of(self.teacher, store.NUMBERS)[0]["payload"]["numbers"]
        self.assertEqual([item["membershipId"] for item in own], [str(self.teacher.id)])
        self.assertEqual(self.of(self.teacher, store.TERMINAL) + self.of(self.teacher, store.STATUS), [])
        self.assertEqual(self.of(self.members["driver"], store.DAY), [])
        self.assertEqual(self.of(self.members["parent"], store.DAY) + self.of(self.members["parent"], store.NUMBERS), [])

    def test_the_people_in_charge_see_everything(self):
        for role in ("proprietor", "principal", "administrator"):
            who = self.members[role]
            self.assertEqual(len(self.of(who, store.DAY)), 1)
            self.assertEqual(len(self.of(who, store.NUMBERS)[0]["payload"]["numbers"]), 6)
            self.assertEqual(len(self.of(who, store.TERMINAL)), 1)
            self.assertEqual(self.of(who, store.STATUS)[0]["payload"]["unmatched"][0]["number"], "999")

    def test_nobody_can_write_a_gate_day_from_the_app(self):
        record_id = f"{self.teacher.id}_{self.day}"
        fake = {"id": record_id, "date": self.day, "inAt": "2026-01-01T06:00:00Z"}
        for who in (self.teacher, self.admin, self.owner):
            self.rejected(self.push(store.DAY, record_id, fake, who=who, operation="update"), "role may not")
            self.rejected(self.push(store.DAY, f"{who.id}_2026-01-01", fake, who=who), "role may not")
            self.rejected(self.push(store.STATUS, "school", {"id": "school"}, who=who, operation="update"), "role may not")
