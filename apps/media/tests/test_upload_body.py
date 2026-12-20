"""The bytes of a direct (local storage) upload: any size the category allows, not only what fits under
Django's limit for form and JSON bodies."""

import os
from io import BytesIO

from django.test import override_settings
from PIL import Image

from apps.media.constants import Status
from apps.sync.models import SyncRecord

from .base import MediaTestCase, make_png


def noisy_png(width=120, height=120) -> bytes:
    """A real picture that does not compress away, so it is bigger than the small limits below."""
    buffer = BytesIO()
    Image.frombytes("RGB", (width, height), os.urandom(width * height * 3)).save(buffer, format="PNG")
    return buffer.getvalue()


class UploadBodyTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        SyncRecord.objects.create(
            school=self.school, entity_type="student_registration", entity_id="REG-BODY-1",
            payload={"registrationId": "REG-BODY-1", "firstName": "Amina", "surname": "Bello", "status": "Active"},
        )

    def start(self, data):
        created = self.initiate(owner_type="student_registration", owner_id="REG-BODY-1", category="profile_photo",
                                data=data, who=self.administrator)
        self.assertEqual(created.status_code, 201, created.content)
        return created.json()["asset"]["id"], created.json()["upload"]["uploadUrl"]

    def put(self, upload_url, data):
        self.client.force_authenticate(self.administrator.user)
        return self.client.generic("PUT", f"/api/v1/{upload_url}", data=data, content_type="image/png")

    # Far above any JSON request here, far below the picture: only the file's own bytes go over it.
    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=4096)
    def test_a_file_bigger_than_the_form_body_limit_is_received_whole(self):
        data = noisy_png()
        self.assertGreater(len(data), 10 * 4096)
        asset_id, upload_url = self.start(data)
        sent = self.put(upload_url, data)
        self.assertEqual(sent.status_code, 200, sent.content)
        done = self.post(f"assets/{asset_id}/complete/", who=self.administrator)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertIn(done.json()["asset"]["status"], (Status.VERIFIED, Status.AVAILABLE, Status.UPLOADED))
        self.assertEqual(self.download_bytes(asset_id, who=self.administrator), data)

    def test_a_body_longer_than_declared_is_refused(self):
        data = make_png(30, 40)
        _, upload_url = self.start(data)
        sent = self.put(upload_url, data + b"extra")
        self.assertEqual(sent.status_code, 400)
        self.assertEqual(sent.json()["code"], "size_mismatch")

    def test_a_body_shorter_than_declared_is_refused(self):
        data = make_png(30, 40)
        _, upload_url = self.start(data)
        sent = self.put(upload_url, data[:-10])
        self.assertEqual(sent.status_code, 400)
        self.assertEqual(sent.json()["code"], "size_mismatch")
