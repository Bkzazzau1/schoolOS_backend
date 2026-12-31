"""Publishing (apps/designs/services.py): only the owner, only a draft that is ready, a new frozen version each time the
draft changes, and the newest version sent to every device."""

from apps.designs.models import SchoolDesignVersion

from .base import APPEARANCE_RECORD, NORTH, PUBLISHED, DesignsTestCase, design, png_base64


class PublishTestCase(DesignsTestCase):
    def setUp(self):
        super().setUp()
        self.save_kit()
        self.print_logo(width=600, height=400)

    def publish(self, design_id="report_card", who=None):
        return self.call("post", f"{design_id}/publish/", who=who)

    def problems(self, response):
        self.assertEqual(response.status_code, 422, response.json())
        self.assertEqual(response.json()["code"], "design_not_ready")
        return {p["code"] for p in response.json()["problems"]}


class PublishTests(PublishTestCase):
    def test_a_ready_draft_becomes_version_one_and_reaches_every_device(self):
        self.ok(self.save_design(document=design(title="Terminal Report")))
        response = self.publish()
        self.assertEqual(response.status_code, 201, response.json())
        body = response.json()
        self.assertTrue(body["created"])
        self.assertEqual((body["version"]["version"], body["version"]["designId"]), (1, "report_card"))
        self.assertEqual(body["version"]["design"]["settings"]["title"], "Terminal Report")

        version = SchoolDesignVersion.objects.get(school=self.school, design_id="report_card")
        self.assertEqual((version.number, version.published_by_id), (1, self.owner.id))
        for role in ("proprietor", "administrator", "principal", "teacher", "parent", "student"):
            published = self.pulled(self.members[role])[(PUBLISHED, "report_card")]
            self.assertEqual((published["version"], published["checksum"]), (1, version.checksum), role)
            self.assertEqual(published["design"], version.design, role)

    def test_publishing_an_unchanged_draft_again_makes_no_new_version(self):
        self.ok(self.save_design())
        self.assertEqual(self.publish().status_code, 201)
        again = self.publish()
        self.assertEqual(again.status_code, 200)
        self.assertFalse(again.json()["created"])
        self.assertEqual(SchoolDesignVersion.objects.filter(school=self.school).count(), 1)

    def test_a_changed_draft_makes_a_new_version_and_the_old_one_never_changes(self):
        self.ok(self.save_design(document=design(title="First")))
        self.publish()
        first = SchoolDesignVersion.objects.get(number=1)
        frozen = (first.design, first.checksum)

        self.ok(self.save_design(document=design(title="Second")))
        self.assertEqual(self.publish().json()["version"]["version"], 2)
        first.refresh_from_db()
        self.assertEqual((first.design, first.checksum), frozen)
        self.assertEqual(first.design["settings"]["title"], "First")
        self.assertEqual(self.stored(PUBLISHED, "report_card").payload["version"], 2)

        # A later edit of the draft, not yet published, changes nothing printed.
        self.ok(self.save_design(document=design(title="Third, not published")))
        self.assertEqual(self.stored(PUBLISHED, "report_card").payload["design"]["settings"]["title"], "Second")

    def test_only_the_owner_publishes(self):
        self.ok(self.save_design())
        for role in ("administrator", "principal", "accountant", "teacher", "parent", "student"):
            self.assertEqual(self.publish(who=self.members[role]).status_code, 403, role)
        self.assertEqual(self.call("post", "report_card/publish/", who=self.other_owner).status_code, 403)
        self.assertFalse(SchoolDesignVersion.objects.exists())

    def test_another_schools_owner_cannot_publish_or_see_this_schools_designs(self):
        self.ok(self.save_design())
        self.publish()
        response = self.call("get", "report_card/versions/", who=self.other_owner, school=self.other_school)
        self.assertEqual(response.json()["versions"], [])
        self.assertEqual(self.call("post", "report_card/publish/", who=self.other_owner, school=self.other_school).status_code, 404)

    def test_there_must_be_a_draft(self):
        self.assertEqual(self.publish().status_code, 404)
        self.assertEqual(self.publish("report_card:primary").status_code, 404)
        self.assertEqual(self.publish("nonsense").status_code, 404)


class ReadinessTests(PublishTestCase):
    def test_what_is_missing_is_listed_and_nothing_is_published(self):
        self.save_kit(motto="", address="", phone="", email="", website="", marks=[])
        self.ok(self.save_design(document=design(
            header={"motto": True, "address": True, "contacts": True},
            mainColour="#FFEE00", accentColour="#202020",
            signatures=[{"markId": "principal", "caption": "Principal"}],
        )))
        self.assertEqual(self.problems(self.publish()), {
            "motto_missing", "address_missing", "contacts_missing",
            "main_colour_too_light", "accent_colour_too_dark", "signature_missing",
        })
        self.assertFalse(SchoolDesignVersion.objects.exists())
        self.assertFalse(PUBLISHED in {t for t, _ in self.pulled(self.owner)})

    def test_the_check_shows_the_same_without_publishing(self):
        self.ok(self.save_design(document=design(mainColour="#FFEE00")))
        for role in ("proprietor", "administrator", "principal"):
            response = self.call("get", "report_card/check/", who=self.members[role])
            self.assertEqual(response.status_code, 200, role)
            self.assertFalse(response.json()["ready"])
            self.assertEqual([p["code"] for p in response.json()["problems"]], ["main_colour_too_light"])
        for role in ("teacher", "accountant", "parent"):
            self.assertEqual(self.call("get", "report_card/check/", who=self.members[role]).status_code, 403, role)
        self.ok(self.save_design(document=design()))
        self.assertEqual(self.call("get", "report_card/check/").json(), {"ready": True, "problems": []})

    def test_every_ready_made_colour_scheme_can_be_read(self):
        from apps.designs.colours import THEME_COLOURS

        self.ok(self.save_design())
        for number, theme in enumerate(THEME_COLOURS):
            self.ok(self.push("school_appearance", "theme", {"themeId": theme}, operation="update" if number else "create"))
            self.assertEqual(self.call("get", "report_card/check/").json()["problems"], [], theme)

    def test_the_owners_own_colours_are_checked_too(self):
        self.ok(self.push("school_appearance", "theme", {"themeId": "custom", "primaryArgb": 0xFFFFF59D, "accentArgb": 0xFFFFFFFF}))
        self.ok(self.save_design())
        self.assertEqual(self.problems(self.publish()), {"main_colour_too_light"})


class LogoTests(PublishTestCase):
    def setUp(self):
        super().setUp()
        SchoolDesignVersion.objects.all().delete()
        from apps.media.models import MediaAsset

        MediaAsset.objects.filter(school=self.school).delete()  # no print logo yet

    def test_a_logo_is_needed_when_one_is_shown(self):
        self.ok(self.save_design())
        self.assertEqual(self.problems(self.publish()), {"logo_missing"})
        self.ok(self.save_design(document=design(header={"logo": False})))
        self.assertEqual(self.publish().status_code, 201)

    def test_the_small_screen_logo_does_for_the_header_when_it_is_sharp_enough(self):
        self.ok(self.save_design())
        self.ok(self.push(*APPEARANCE_RECORD, {"themeId": "ocean", "logo": png_base64(100, 80)}))
        self.assertEqual(self.problems(self.publish()), {"logo_too_small"})
        self.ok(self.push(*APPEARANCE_RECORD, {"themeId": "ocean", "logo": png_base64(256, 256)}, operation="update"))
        self.assertEqual(self.publish().status_code, 201)

    def test_a_watermark_needs_a_large_print_logo(self):
        self.ok(self.save_design(document=design(watermark="logo")))
        self.print_logo(width=300, height=200)
        response = self.publish()
        self.assertEqual(self.problems(response), {"logo_too_small"})
        self.assertIn("watermark", response.json()["message"])
        self.print_logo(width=900, height=900)
        self.assertEqual(self.publish().status_code, 201)

    def test_the_newest_ready_print_logo_counts_and_it_must_be_png_or_jpeg(self):
        self.ok(self.save_design())
        self.print_logo(width=600, mime="image/webp")
        self.assertEqual(self.problems(self.publish()), {"logo_wrong_type"})
        self.print_logo(width=40, status="pending_upload")  # not ready: ignored
        self.print_logo(width=600, mime="image/jpeg")
        self.assertEqual(self.publish().status_code, 201)


class SignatureTests(PublishTestCase):
    def test_a_signature_needs_its_picture_in_png_or_jpeg(self):
        signed = design(signatures=[{"markId": "principal", "caption": "Principal"}])
        self.ok(self.save_design(document=signed))
        self.assertEqual(self.problems(self.publish()), {"signature_no_picture"})
        self.mark_picture(mime="image/gif")
        self.assertEqual(self.problems(self.publish()), {"signature_wrong_type"})
        self.mark_picture()
        response = self.publish()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["version"]["design"]["settings"]["signatures"], [{"markId": "principal", "caption": "Principal"}])


class VersionTests(PublishTestCase):
    def setUp(self):
        super().setUp()
        for title in ("First", "Second"):
            self.ok(self.save_design(document=design(title=title)))
            self.publish()

    def test_every_version_is_kept_newest_first_and_each_can_be_read_whole(self):
        for role in ("proprietor", "administrator", "principal"):
            listed = self.call("get", "report_card/versions/", who=self.members[role]).json()["versions"]
            self.assertEqual([v["version"] for v in listed], [2, 1], role)
            self.assertNotIn("design", listed[0])
        first = self.call("get", "report_card/versions/1/").json()["version"]
        self.assertEqual(first["design"]["settings"]["title"], "First")
        self.assertEqual(self.call("get", "report_card/versions/9/").status_code, 404)
        for role in ("teacher", "parent"):
            self.assertEqual(self.call("get", "report_card/versions/", who=self.members[role]).status_code, 403, role)

    def test_the_templates_are_listed_with_their_starting_settings(self):
        body = self.call("get", "templates/").json()
        self.assertEqual(body["format"], 1)
        self.assertEqual({t["key"] for t in body["templates"]}, {"classic", "clean"})
        classic = next(t for t in body["templates"] if t["key"] == "classic")
        self.assertEqual(classic["defaults"]["labels"]["exam"], "Exam")
        self.assertEqual(self.call("get", "templates/", who=self.members["teacher"]).status_code, 403)


class CampusPublishTests(PublishTestCase):
    """The principal the owner limited to the North campus, where the primary section is."""

    def setUp(self):
        super().setUp()
        for design_id in ("report_card", "report_card:primary", "report_card:secondary"):
            self.ok(self.save_design(design_id))
            self.assertEqual(self.publish(design_id).status_code, 201, design_id)
        self.principal = self.members["principal"]
        self.limit(self.principal, NORTH)

    def test_another_campuses_design_does_not_exist_for_them(self):
        for design_id in ("report_card", "report_card:primary"):
            self.assertEqual(self.call("get", f"{design_id}/versions/", who=self.principal).status_code, 200, design_id)
            self.assertEqual(self.call("get", f"{design_id}/check/", who=self.principal).status_code, 200, design_id)
        for path in ("versions/", "versions/1/", "check/"):
            self.assertEqual(self.call("get", f"report_card:secondary/{path}", who=self.principal).status_code, 404, path)

    def test_their_devices_receive_only_the_schools_design_and_their_campuses(self):
        published = {key for key in self.pulled(self.principal) if key[0] == PUBLISHED}
        self.assertEqual(published, {(PUBLISHED, "report_card"), (PUBLISHED, "report_card:primary")})
        self.assertEqual(len({key for key in self.pulled(self.members["parent"]) if key[0] == PUBLISHED}), 3)
