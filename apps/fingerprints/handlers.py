from datetime import datetime

from apps.core.errors import Rejected
from apps.schoollife.community.common import display_name
from apps.sync.models import SyncRecord
from apps.sync.registry import EntityHandler, MutationContext

from . import scans, services


class FingerprintReaderHandler(EntityHandler):
    """A reader the school uses. Connecting one the first time takes one of the places
    SkulGen activated for the school; SkulGen frees a place from its console. Once
    connected, only its name can be changed here."""

    entity_type = services.READER
    roles = services.OPERATORS
    # Removed by SkulGen, then connected again: it takes a place again.
    revives_deleted = True

    def visible(self, membership, payload):
        return payload if membership.role in services.OPERATORS else None

    def clean(self, ctx: MutationContext) -> dict:
        school_id = ctx.membership.school_id
        if not services.READER_ID.match(ctx.entity_id or ""):
            raise Rejected("This reader's id could not be read. Unplug it and connect it again.")
        label = " ".join(str(ctx.payload.get("label") or "").split())[:64]
        old = ctx.existing
        if old is not None:
            return {**old, "label": label or old.get("label") or ""}
        kind = ctx.payload.get("kind")
        if kind not in services.READER_KINDS:
            raise Rejected(
                "Say whether the reader is plugged into a phone (USB), connected by Bluetooth, or plugged into a computer."
            )
        elsewhere = (
            SyncRecord.objects.filter(entity_type=services.READER, entity_id=ctx.entity_id, deleted=False)
            .exclude(school_id=school_id)
            .exists()
        )
        if elsewhere:
            raise Rejected("This reader is registered to another school. SkulGen can move it: call SkulGen.")
        allowed = services.readers_allowed(school_id)
        used = len(services.readers_in_use(school_id))
        if allowed == 0:
            raise Rejected(
                "Fingerprint readers are an add-on. The school owner orders them from SkulGen on the "
                "Fingerprint Reader page; once SkulGen activates them, connect the reader here."
            )
        if used >= allowed:
            raise Rejected(
                f"Your school has {allowed} fingerprint reader{'s' if allowed != 1 else ''} activated, "
                "and all are in use. The school owner can order another from SkulGen."
            )
        return {
            "id": ctx.entity_id,
            "kind": kind,
            "label": label or services.READER_LABELS[kind],
            "registeredByName": display_name(ctx.membership),
            "registeredAt": ctx.now,
        }

    def after_write(self, ctx: MutationContext, stored: dict) -> None:
        services.anchor_for(ctx.membership.school_id, stored["id"], stored.get("label") or "")
        services.publish_setup(ctx.membership.school_id)


class FingerprintSetupHandler(EntityHandler):
    """Server-made: how many readers SkulGen activated. Read-only here."""

    entity_type = services.SETUP

    def visible(self, membership, payload):
        return payload if membership.role in services.OPERATORS else None


class FingerprintPersonHandler(EntityHandler):
    """Server-made: whose fingers are registered (never the fingerprints themselves)."""

    entity_type = services.PERSON

    def visible(self, membership, payload):
        return payload if services.may_see_person(membership, payload) else None


class FingerprintScanHandler(EntityHandler):
    """A recognition at a reader. Kept as evidence; nobody downloads it."""

    entity_type = services.SCAN
    roles = services.OPERATORS

    def visible(self, membership, payload):
        return None

    def clean(self, ctx: MutationContext) -> dict:
        if ctx.existing is not None:
            return ctx.existing  # the same scan sent again
        now = datetime.fromisoformat(ctx.now.replace("Z", "+00:00"))
        return scans.clean(ctx.membership, ctx.entity_id, ctx.payload, now)

    def after_write(self, ctx: MutationContext, stored: dict) -> None:
        if ctx.existing is None:
            scans.apply(ctx.membership, stored)


HANDLERS = [FingerprintReaderHandler(), FingerprintSetupHandler(), FingerprintPersonHandler(), FingerprintScanHandler()]
