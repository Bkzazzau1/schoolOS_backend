import base64
import io
import uuid
from datetime import timedelta

from django.utils import timezone
from PIL import Image

from apps.media.constants import MediaType, Status, StorageProvider
from apps.media.models import MediaAsset
from apps.staff.tests.helpers import StaffTestCase
from apps.sync.models import SyncRecord

KIT, MARK, DESIGN, PUBLISHED = "school_brand_kit", "school_brand_mark", "school_design", "school_design_published"
APPEARANCE_RECORD = ("school_appearance", "theme")
NORTH, SOUTH = "CAMPUS-NORTH", "CAMPUS-SOUTH"


def png_base64(width, height) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (20, 60, 120)).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def design(template="classic", **settings):
    return {"format": 1, "product": "report_card", "template": template, "settings": settings}


class DesignsTestCase(StaffTestCase):
    """A school with two campuses, a section on each, and every role."""

    def setUp(self):
        super().setUp()
        for campus_id, name in ((NORTH, "North"), (SOUTH, "South")):
            SyncRecord.objects.create(school=self.school, entity_type="campus", entity_id=campus_id,
                                      payload={"id": campus_id, "name": name})
        for section_id, stage, campus_id in (("primary", "Primary", NORTH), ("secondary", "Secondary", SOUTH)):
            SyncRecord.objects.create(
                school=self.school, entity_type="academic_section", entity_id=section_id,
                payload={"id": section_id, "name": f"{stage} School", "stage": stage, "campusId": campus_id},
            )
        self._age = 0

    # -- records -------------------------------------------------------------------------------------------------

    def kit(self, **over):
        body = {
            "motto": "Knowledge is light", "address": "4 Ahmadu Bello Way\nKaduna", "phone": "+234 803 000 0000",
            "email": "office@brightgate.ng", "website": "brightgate.ng",
            "marks": [
                {"id": "principal", "kind": "signature", "label": "Principal", "name": "Mrs. Hauwa Sule",
                 "allowedMembershipIds": [str(self.members["principal"].id)]},
                {"id": "school-stamp", "kind": "stamp", "label": "School stamp", "allowedMembershipIds": []},
            ],
        }
        body.update(over)
        return body

    def save_kit(self, **over):
        operation = "update" if SyncRecord.objects.filter(school=self.school, entity_type=KIT).exists() else "create"
        self.ok(self.push(KIT, "brand-kit", self.kit(**over), operation=operation))

    def save_design(self, design_id="report_card", document=None, *, who=None, **over):
        operation = "update" if SyncRecord.objects.filter(
            school=self.school, entity_type=DESIGN, entity_id=design_id
        ).exists() else "create"
        body = {"name": "Our report card", "design": document or design(), **over}
        return self.push(DESIGN, design_id, body, operation=operation, who=who)

    def limit(self, membership, campus_id, entity_id="JOB-1"):
        """The owner limits this person to one campus (a job assignment, as apps/owner/jobs/access.py reads it)."""
        SyncRecord.objects.create(
            school=self.school, entity_type="owner_job_assignment", entity_id=entity_id,
            payload={"status": "active", "membershipId": str(membership.id), "duties": [],
                     "campusId": campus_id, "scope": "campus"},
        )

    # -- files ---------------------------------------------------------------------------------------------------

    def picture(self, owner_type, owner_id, category, *, width=600, height=600, mime="image/png", status=Status.AVAILABLE):
        """A file already uploaded and checked, each newer than the last."""
        asset = MediaAsset.objects.create(
            school=self.school, owner_type=owner_type, owner_id=owner_id, category=category,
            stored_filename="f.png", mime_type=mime, media_type=MediaType.IMAGE, byte_size=10,
            checksum_sha256="0" * 64, storage_provider=StorageProvider.LOCAL, storage_key=f"test/{uuid.uuid4()}.png",
            status=status, width=width, height=height,
        )
        self._age += 1
        MediaAsset.objects.filter(id=asset.id).update(created_at=timezone.now() + timedelta(seconds=self._age))
        return asset

    def print_logo(self, **kwargs):
        return self.picture(KIT, "brand-kit", "school_logo", **kwargs)

    def mark_picture(self, mark_id="principal", **kwargs):
        return self.picture(MARK, mark_id, "brand_mark", **kwargs)

    # -- http ----------------------------------------------------------------------------------------------------

    def call(self, method, path, who=None, body=None, school=None):
        who = who or self.owner
        self.client.force_authenticate(who.user)
        url = f"/api/v1/schools/{(school or self.school).id}/designs/{path}"
        return getattr(self.client, method)(url, body or {}, format="json") if method == "post" else self.client.get(url)

    def pulled(self, who):
        self.client.force_authenticate(who.user)
        query = {"school": str(self.school.id), "membership": str(who.id), "limit": 500}
        found = self.client.get("/api/v1/sync/pull/", query).json()
        return {(r["entityType"], r["entityId"]): r["payload"] for r in found["records"] if r.get("payload") is not None}
