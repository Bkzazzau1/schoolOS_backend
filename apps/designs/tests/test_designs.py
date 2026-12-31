"""Draft designs as synced records (apps/designs/handlers.py): who edits and reads them, what their ids mean, how
strictly the design format is checked, and campus isolation."""

import json
from pathlib import Path

from .base import DESIGN, NORTH, PUBLISHED, DesignsTestCase, design

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class DraftTests(DesignsTestCase):
    def test_the_owner_and_the_administrator_save_drafts_completed_and_stamped(self):
        self.ok(self.save_design(document=design(title="Terminal Report", header={"motto": True}), evil="x"))
        stored = self.stored(DESIGN, "report_card").payload
        self.assertEqual((stored["product"], stored["section"], stored["name"]), ("report_card", None, "Our report card"))
        settings = stored["design"]["settings"]
        self.assertEqual(settings["title"], "Terminal Report")
        # A switch left out keeps its template's starting value.
        self.assertEqual(settings["header"], {"logo": True, "motto": True, "address": False, "contacts": False})
        self.assertEqual(settings["labels"]["ca"], "CA")
        self.assertEqual(stored["updatedByMembershipId"], str(self.owner.id))
        self.assertNotIn("evil", stored)

        administrator = self.members["administrator"]
        self.ok(self.save_design(document=design("clean"), who=administrator))
        stored = self.stored(DESIGN, "report_card").payload
        self.assertEqual((stored["design"]["template"], stored["updatedByMembershipId"]), ("clean", str(administrator.id)))

    def test_nobody_else_changes_drafts(self):
        for role in ("principal", "accountant", "teacher", "staff", "parent", "student"):
            self.rejected(self.save_design(who=self.members[role]))
        self.assertEqual(self.push(DESIGN, "report_card", {"design": design()}, who=self.other_owner, school=self.school).status_code, 403)

    def test_drafts_go_to_the_owner_the_administrator_and_the_principal_only(self):
        self.ok(self.save_design())
        for role in ("proprietor", "administrator", "principal"):
            self.assertIn((DESIGN, "report_card"), self.pulled(self.members[role]), role)
        for role in ("accountant", "teacher", "staff", "parent", "student"):
            self.assertNotIn((DESIGN, "report_card"), self.pulled(self.members[role]), role)

    def test_the_id_names_the_product_and_the_section(self):
        self.ok(self.save_design("report_card:primary"))
        self.assertEqual(self.stored(DESIGN, "report_card:primary").payload["section"], "primary")
        for bad in ("exam_sheet", "report_card:", "report-card", "report_card:nowhere"):
            self.rejected(self.save_design(bad))
        self.rejected(self.save_design("report_card:secondary", section="primary"), "its id names")
        self.rejected(self.save_design("report_card", product="exam_sheet"), "its id names")

    def test_a_draft_cannot_be_deleted(self):
        self.ok(self.save_design())
        self.rejected(self.push(DESIGN, "report_card", operation="delete"))

    def test_nobody_writes_a_published_design_not_even_the_owner(self):
        for role in ("proprietor", "administrator", "principal", "teacher", "parent"):
            self.rejected(self.push(PUBLISHED, "report_card", {"design": design()}, who=self.members[role]), "publishes")


class FormatTests(DesignsTestCase):
    def test_a_setting_the_server_does_not_know_is_refused_never_skipped(self):
        for path in sorted((EXAMPLES / "refused").glob("*.json")):
            self.rejected(self.save_design(document=json.loads(path.read_text(encoding="utf-8"))), None)

    def test_each_setting_must_be_what_it_says(self):
        for document in (
            "not a design",
            {**design(), "extra": 1},
            {**design(), "format": True},
            {**design(), "product": "exam_sheet"},
            {**design(), "settings": []},
            design(mainColour="red"),
            design(mainColour="#12345"),
            design(mainColour="#0B5D3B\n"),
            design(signatures=[{"markId": "head\n", "caption": "Head"}]),
            design(header={"logo": "yes"}),
            design(header=True),
            design(watermark="FAKE"),
            design(title=""),
            design(title="x" * 41),
            design(labels={"ca": ""}),
            design(labels={"score": "Score"}),
            design(subjectOrder="byScore"),
            design(subjectsFirst=["Mathematics", "mathematics"]),
            design(subjectsFirst=[f"Subject {n}" for n in range(31)]),
            design(signatures=[{"markId": f"m{n}", "caption": "Head"} for n in range(4)]),
            design(signatures=[{"markId": "head", "caption": "Head"}, {"markId": "head", "caption": "Again"}]),
            design(signatures=[{"markId": "head"}]),
            design(signatures=[{"markId": "head", "caption": "Head", "x": 1, "y": 2}]),
            design(footer="one\ntwo\nthree"),
        ):
            self.rejected(self.save_design(document=document), None)

    def test_the_shared_examples_are_accepted_as_they_are(self):
        for path in sorted(EXAMPLES.glob("*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            self.ok(self.save_design(document=document))
            self.assertEqual(self.stored(DESIGN, "report_card").payload["design"], document, path.name)


class CampusDesignTests(DesignsTestCase):
    """The administrator the owner limited to the North campus, where the primary section is."""

    def setUp(self):
        super().setUp()
        self.ok(self.save_design())
        self.ok(self.save_design("report_card:primary"))
        self.ok(self.save_design("report_card:secondary"))
        self.admin = self.members["administrator"]
        self.limit(self.admin, NORTH)

    def test_they_change_only_their_own_campus_sections_design(self):
        self.ok(self.save_design("report_card:primary", who=self.admin))
        self.rejected(self.save_design("report_card:secondary", who=self.admin), "not on it")
        self.rejected(self.save_design("report_card", who=self.admin), "every campus")

    def test_they_receive_the_schools_design_and_their_own_campuses_only(self):
        drafts = {key for key in self.pulled(self.admin) if key[0] == DESIGN}
        self.assertEqual(drafts, {(DESIGN, "report_card"), (DESIGN, "report_card:primary")})
        everything = {key for key in self.pulled(self.owner) if key[0] == DESIGN}
        self.assertEqual(len(everything), 3)


class PrintAccessTests(DesignsTestCase):
    """The owner can take SkulGen Print away from the administrator (Access & Activities): then the designs are closed
    to them on the server too, not only hidden in the app. The brand kit stays readable: every document needs it."""

    def setUp(self):
        super().setUp()
        self.ok(self.save_design())
        self.save_kit()
        self.admin = self.members["administrator"]

    def block(self, how):
        from apps.access.models import MembershipActivity, RoleActivity

        if how == "person":
            MembershipActivity.objects.create(
                membership=self.admin, activity="administrator.printing", effect=MembershipActivity.Effect.BLOCK,
            )
        else:
            RoleActivity.objects.create(
                school=self.school, role="administrator", activity="administrator.printing", enabled=False,
            )

    def test_it_is_open_until_the_owner_closes_it(self):
        self.ok(self.save_design(who=self.admin))
        self.assertEqual(self.call("get", "templates/", who=self.admin).status_code, 200)
        self.assertEqual(self.call("get", "report_card/check/", who=self.admin).status_code, 200)

    def test_closed_for_one_person_or_for_every_administrator(self):
        for how in ("person", "role"):
            with self.subTest(how=how):
                self.block(how)
                self.rejected(self.save_design(who=self.admin), "not available")
                pulled = self.pulled(self.admin)
                self.assertNotIn((DESIGN, "report_card"), pulled)
                self.assertIn(("school_brand_kit", "brand-kit"), pulled)
                for method, path in (("get", "templates/"), ("get", "report_card/check/"), ("get", "report_card/versions/"),
                                     ("post", "preview/")):
                    answer = self.call(method, path, who=self.admin, body={"design": design()})
                    self.assertEqual(answer.status_code, 403, (how, path))
                from apps.access.models import MembershipActivity, RoleActivity

                MembershipActivity.objects.all().delete()
                RoleActivity.objects.all().delete()

    def test_the_owner_always_has_it(self):
        from apps.access.models import RoleActivity

        RoleActivity.objects.create(school=self.school, role="proprietor", activity="owner.printing", enabled=False)
        self.ok(self.save_design())
        self.assertEqual(self.call("get", "templates/").status_code, 200)
