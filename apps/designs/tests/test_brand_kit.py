"""The brand kit (apps/designs/brand_kit.py): the owner keeps it, everyone in the school reads it, and the pictures of
signatures and stamps are only for the owner and the people the owner names."""

from apps.media import registry as media_registry

from .base import KIT, MARK, DesignsTestCase

ROLES_BUT_OWNER = ("principal", "administrator", "accountant", "teacher", "staff", "parent", "student")


class BrandKitTests(DesignsTestCase):
    def test_the_owner_keeps_it_cleaned_and_stamped_by_the_server(self):
        self.save_kit(evil="x", updatedByMembershipId="fake", updatedAt="1999-01-01")
        stored = self.stored(KIT, "brand-kit").payload
        self.assertEqual(stored["motto"], "Knowledge is light")
        self.assertEqual(stored["address"], "4 Ahmadu Bello Way\nKaduna")
        self.assertEqual(stored["updatedByMembershipId"], str(self.owner.id))
        self.assertNotEqual(stored["updatedAt"], "1999-01-01")
        self.assertNotIn("evil", stored)
        self.assertEqual([m["id"] for m in stored["marks"]], ["principal", "school-stamp"])
        self.assertEqual(stored["marks"][0]["allowedMembershipIds"], [str(self.members["principal"].id)])

    def test_everything_but_the_marks_may_be_left_empty(self):
        self.ok(self.push(KIT, "brand-kit", {"motto": ""}))
        stored = self.stored(KIT, "brand-kit").payload
        self.assertEqual((stored["motto"], stored["phone"], stored["marks"]), ("", "", []))

    def test_only_the_owner_changes_it(self):
        for role in ROLES_BUT_OWNER:
            self.rejected(self.push(KIT, "brand-kit", self.kit(), who=self.members[role]))
        self.assertEqual(self.push(KIT, "brand-kit", self.kit(), who=self.other_owner, school=self.school).status_code, 403)

    def test_a_school_has_one(self):
        self.rejected(self.push(KIT, "another", self.kit()), "one brand kit")

    def test_it_cannot_be_deleted(self):
        self.save_kit()
        self.rejected(self.push(KIT, "brand-kit", operation="delete"))

    def test_bad_values_are_refused(self):
        mark = {"id": "head", "kind": "signature", "label": "Head", "allowedMembershipIds": []}
        for over in (
            {"motto": "x" * 121},
            {"motto": "bad\x07bell"},
            {"address": "1\n2\n3\n4"},
            {"phone": "call me"},
            {"email": "not-an-email"},
            {"website": "not a site"},
            {"marks": "principal"},
            {"marks": [{**mark, "id": f"m{n}"} for n in range(7)]},
            {"marks": [mark, mark]},
            {"marks": [{**mark, "id": "Has Spaces"}]},
            {"marks": [{**mark, "id": "head\n"}]},
            {"marks": [{**mark, "kind": "drawing"}]},
            {"marks": [{**mark, "label": ""}]},
            {"marks": [{**mark, "allowedMembershipIds": "everyone"}]},
        ):
            self.rejected(self.push(KIT, "brand-kit", self.kit(**over)), None)

    def test_only_someone_who_works_here_may_be_named_on_a_mark(self):
        def named(*ids):
            return self.kit(marks=[{"id": "head", "kind": "signature", "label": "Head", "allowedMembershipIds": list(ids)}])

        for stranger in (self.members["parent"].id, self.members["student"].id, self.other_principal.id, "not-an-id"):
            self.rejected(self.push(KIT, "brand-kit", named(str(stranger))), "works at this school")
        teacher, accountant = str(self.members["teacher"].id), str(self.members["accountant"].id)
        self.ok(self.push(KIT, "brand-kit", named(teacher, accountant, teacher)))
        self.assertEqual(self.stored(KIT, "brand-kit").payload["marks"][0]["allowedMembershipIds"], sorted([teacher, accountant]))

    def test_everyone_reads_it_but_only_the_owner_sees_who_is_named(self):
        self.save_kit()
        owner_view = self.pulled(self.owner)[(KIT, "brand-kit")]
        self.assertEqual(owner_view["marks"][0]["allowedMembershipIds"], [str(self.members["principal"].id)])
        for role in ROLES_BUT_OWNER:
            seen = self.pulled(self.members[role])[(KIT, "brand-kit")]
            self.assertEqual(seen["motto"], "Knowledge is light", role)
            for mark in seen["marks"]:
                self.assertNotIn("allowedMembershipIds", mark, role)
            self.assertEqual(seen["marks"][0]["mayUse"], role == "principal", role)
            self.assertFalse(seen["marks"][1]["mayUse"], role)

    def test_another_school_never_receives_it(self):
        self.save_kit()
        self.client.force_authenticate(self.other_owner.user)
        found = self.client.get("/api/v1/sync/pull/", {"school": str(self.other_school.id)}).json()["records"]
        self.assertNotIn(KIT, {r["entityType"] for r in found})


class BrandKitFileTests(DesignsTestCase):
    def setUp(self):
        super().setUp()
        self.save_kit()

    def start_upload(self, who, owner_type, owner_id, category, school=None):
        self.client.force_authenticate(who.user)
        return self.client.post(
            f"/api/v1/schools/{(school or self.school).id}/media/assets/?membership={who.id}",
            {"ownerType": owner_type, "ownerId": owner_id, "category": category, "fileName": "logo.png",
             "mimeType": "image/png", "byteSize": 1000, "sha256": "a" * 64},
            format="json",
        )

    def test_the_owner_adds_the_print_logo_and_everyone_may_see_it(self):
        self.assertEqual(self.start_upload(self.owner, KIT, "brand-kit", "school_logo").status_code, 201)
        for role in ROLES_BUT_OWNER:
            self.assertEqual(self.start_upload(self.members[role], KIT, "brand-kit", "school_logo").status_code, 403, role)
        kind = media_registry.get(KIT)
        for role in ("proprietor", *ROLES_BUT_OWNER):
            self.assertTrue(kind.can_view(self.members[role], "brand-kit"), role)

    def test_a_print_logo_needs_the_brand_kit_first_and_this_school(self):
        self.assertEqual(self.start_upload(self.other_owner, KIT, "brand-kit", "school_logo", school=self.other_school).status_code, 404)

    def test_a_signature_is_only_for_the_owner_and_the_people_named_on_it(self):
        principal, administrator = self.members["principal"], self.members["administrator"]
        self.assertEqual(self.start_upload(self.owner, MARK, "principal", "brand_mark").status_code, 201)
        self.assertEqual(self.start_upload(principal, MARK, "principal", "brand_mark").status_code, 201)
        self.assertEqual(self.start_upload(administrator, MARK, "principal", "brand_mark").status_code, 403)
        # Nobody but the owner is named on the stamp.
        self.assertEqual(self.start_upload(principal, MARK, "school-stamp", "brand_mark").status_code, 403)

        kind = media_registry.get(MARK)
        self.assertTrue(kind.can_view(self.owner, "principal"))
        self.assertTrue(kind.can_view(principal, "principal"))
        for role in ("administrator", "accountant", "teacher", "staff", "parent", "student"):
            self.assertFalse(kind.can_view(self.members[role], "principal"), role)
        self.assertFalse(kind.exists(self.other_school, "principal"))

    def test_a_named_person_retires_only_their_own_picture_and_the_owner_any(self):
        principal = self.members["principal"]
        kind = media_registry.get(MARK)
        self.assertTrue(kind.can_manage(principal, "principal", str(principal.id)))
        self.assertFalse(kind.can_manage(principal, "principal", str(self.owner.id)))
        self.assertTrue(kind.can_manage(self.owner, "principal", str(principal.id)))
        self.assertFalse(kind.can_manage(self.members["administrator"], "principal", str(self.members["administrator"].id)))

    def test_a_mark_taken_out_of_the_kit_has_no_files_any_more(self):
        self.save_kit(marks=[])
        self.assertEqual(self.start_upload(self.owner, MARK, "principal", "brand_mark").status_code, 404)
        self.assertFalse(media_registry.get(MARK).can_view(self.owner, "principal"))

    def test_a_name_struck_off_a_mark_loses_it_at_once(self):
        kit = self.kit()
        kit["marks"][0]["allowedMembershipIds"] = []
        self.ok(self.push(KIT, "brand-kit", kit, operation="update"))
        self.assertEqual(self.start_upload(self.members["principal"], MARK, "principal", "brand_mark").status_code, 403)
