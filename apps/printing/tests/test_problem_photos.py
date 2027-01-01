"""A photo with a problem the school reports (print.md 6, step 8): uploaded for the order first, sent with the
problem, opened by SkulGen staff in the console, and never by the printer or anyone outside the school."""

from django.test import Client
from django.urls import reverse

from apps.media.constants import Status as MediaStatus
from apps.media.models import MediaAsset
from apps.media.storage import get_storage
from apps.printing import production
from apps.printing.models import PrintDispute

from .test_production import PrinterSetup, png_bytes


class ProblemPhotoTests(PrinterSetup):
    def setUp(self):
        super().setUp()
        self.job = self.assign()

    def send_out(self):
        production.accept(self.printer, self.job.id)
        production.start(self.printer, self.job.id)
        production.quality_checked(self.printer, self.job.id, photo=png_bytes(), photo_type="image/png", note="")
        self.pay_balance()
        production.dispatched(self.printer, self.job.id, carrier="GIG Logistics", tracking="WB-123", note="")

    def upload(self, who=None, status=201, mime_type="image/png", order_id=None):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        response = self.client.post(
            f"/api/v1/schools/{self.school.id}/media/assets/?membership={who.id}",
            {"ownerType": "print_order_problem", "ownerId": order_id or self.order_json["id"],
             "category": "print_problem_photo", "fileName": "box.png", "mimeType": mime_type, "byteSize": 2048,
             "sha256": "b" * 64},
            format="json",
        )
        self.assertEqual(response.status_code, status, response.content)
        if status != 201:
            return None
        body = response.json()
        asset_id = (body.get("asset") or body)["id"]
        asset = MediaAsset.objects.get(id=asset_id)
        get_storage().write_bytes(asset.storage_key, png_bytes(), mime_type="image/png")
        MediaAsset.objects.filter(id=asset_id).update(status=MediaStatus.AVAILABLE)
        return asset_id

    def report(self, **over):
        body = {"kind": "damaged", "description": "The box was wet and six cards are stained.", **over}
        return self.post(f"orders/{self.order_json['id']}/report-problem/", body)

    def test_a_problem_is_reported_with_a_photo_that_skulgen_staff_open(self):
        self.upload(status=403)  # nothing to report yet: the order has not gone out
        self.send_out()
        photo = self.upload()
        response = self.report(photoAssetId=photo)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["problem"]["hasPhoto"])
        dispute = PrintDispute.objects.get()
        self.assertEqual(str(dispute.photo_id), photo)
        page = Client()
        page.force_login(self.staff_user)
        order_page = page.get(reverse("console:print_order", args=[self.order_json["id"]]))
        photo_url = reverse("console:print_problem_photo", args=[dispute.id])
        self.assertContains(order_page, photo_url)
        opened = page.get(photo_url)
        self.assertEqual((opened.status_code, opened["Content-Type"]), (200, "image/png"))
        self.assertEqual(opened.content, png_bytes())
        self.assertEqual(opened["Cache-Control"], "private, no-store")
        # A problem is open now: no more photos for it.
        self.upload(status=403)

    def test_only_skulgen_staff_open_the_photo(self):
        self.send_out()
        self.report(photoAssetId=self.upload())
        url = reverse("console:print_problem_photo", args=[PrintDispute.objects.get().id])
        for user in (self.owner.user, self.printer):
            outsider = Client()
            outsider.force_login(user)
            response = outsider.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)

    def test_a_problem_without_a_photo_still_goes(self):
        self.send_out()
        response = self.report()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["problem"]["hasPhoto"])

    def test_the_photo_must_be_this_orders_ready_and_unused(self):
        self.send_out()
        for bad in ("not-an-id", "00000000-0000-0000-0000-000000000000"):
            response = self.report(photoAssetId=bad)
            self.assertEqual(response.status_code, 422, response.content)
            self.assertIn("no such photo", response.json()["message"])
        waiting = self.upload()
        MediaAsset.objects.filter(id=waiting).update(status=MediaStatus.PENDING_UPLOAD)
        refused = self.report(photoAssetId=waiting).json()
        self.assertEqual(refused["code"], "photo_not_ready")
        self.assertIn("still being checked", refused["message"])
        self.assertFalse(PrintDispute.objects.exists())

    def test_only_whoever_follows_the_orders_contents_uploads_one(self):
        self.send_out()
        self.upload(who=self.members["teacher"], status=403)
