"""Files SkulGen makes itself (a printed report card, say), stored the same way as an upload.

The app never sends these: the server writes the bytes, so there is nothing to wait for and nothing to verify, and the
file is ready at once. It is checked against its category exactly like an upload (validation.check_intent), so a
feature cannot store a kind of file its category does not allow. Who may read it is the owning feature's own rule;
the file is private.
"""

from . import audit, validation
from .constants import Status, Visibility
from .models import MediaAsset
from .storage import get_storage
from .uploads import MediaError
from .validation import UploadRefused


def store_generated(school, *, owner_type: str, owner_id: str, category: str, file_name: str, data: bytes,
                    mime_type: str, made_for=None) -> MediaAsset:
    """Store `data` and return its asset, ready to read. `made_for` is the membership it was made for, if any."""
    try:
        intent = validation.check_intent(
            category=category, declared_mime_type=mime_type, declared_byte_size=len(data),
            original_filename=file_name, school_id=school.id,
        )
    except UploadRefused as error:
        raise MediaError(error.code, error.message) from error
    storage = get_storage()
    storage.write_bytes(intent.storage_key, data, mime_type=intent.mime_type)
    asset = MediaAsset.objects.create(
        school=school,
        uploaded_by=made_for,
        owner_type=owner_type,
        owner_id=owner_id,
        category=category,
        original_filename=intent.safe_original_filename,
        stored_filename=intent.stored_filename,
        mime_type=intent.mime_type,
        media_type=intent.media_type,
        byte_size=len(data),
        checksum_sha256=validation.sha256_of(data),
        storage_provider=storage.provider,
        storage_key=intent.storage_key,
        visibility=Visibility.PRIVATE,
        status=Status.AVAILABLE,
    )
    audit.record(school, "generated", actor=made_for, obj=asset, owner_type=owner_type, category=category, byte_size=len(data))
    return asset
