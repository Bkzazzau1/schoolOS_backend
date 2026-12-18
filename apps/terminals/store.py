"""Writing the synced records this feature owns from the server side."""

from apps.sync.models import SyncRecord

TERMINAL = "staff_gate_terminal"
NUMBERS = "staff_gate_numbers"
DAY = "staff_gate_day"
STATUS = "staff_gate_status"
ORDER = "staff_gate_order"
#: The numbers list and the status are one record per school.
SCHOOL_ID = "school"


def read(school_id, entity_type: str, entity_id: str) -> dict | None:
    return (
        SyncRecord.objects.filter(school_id=school_id, entity_type=entity_type, entity_id=entity_id, deleted=False)
        .values_list("payload", flat=True)
        .first()
    )


def write(school_id, entity_type: str, entity_id: str, payload: dict) -> None:
    """Store a record the server itself decides. Nothing is written - and no
    phone is told to download anything - when it has not changed."""
    record = (
        SyncRecord.objects.select_for_update()
        .filter(school_id=school_id, entity_type=entity_type, entity_id=entity_id)
        .first()
    )
    if record is None:
        SyncRecord.objects.create(school_id=school_id, entity_type=entity_type, entity_id=entity_id, payload=payload)
        return
    if record.payload == payload and not record.deleted:
        return
    record.payload = payload
    record.deleted = False
    record.version += 1
    record.updated_by = None
    record.save(update_fields=["payload", "deleted", "version", "updated_by", "updated_at"])


def remove(school_id, entity_type: str, entity_id: str) -> None:
    """Take a server-decided record away; phones are told it is gone."""
    record = (
        SyncRecord.objects.select_for_update()
        .filter(school_id=school_id, entity_type=entity_type, entity_id=entity_id, deleted=False)
        .first()
    )
    if record is None:
        return
    record.deleted = True
    record.version += 1
    record.updated_by = None
    record.save(update_fields=["deleted", "version", "updated_by", "updated_at"])
