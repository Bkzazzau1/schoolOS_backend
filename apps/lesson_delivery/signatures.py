"""A signer's own signature (docs/contracts/lesson-plan-signing.md, "Your signature").

Each person who signs lesson plans keeps one signature: drawn with a finger in the app, or a photo of it signed on
paper. The server keeps it as a private picture that nobody else can download: it only ever leaves the server
printed on a plan the person signed. The server cleans what it is sent, so a photo prints like ink: the paper turns
transparent, the picture is cropped to the signature and kept no larger than it needs to be. A new signature
replaces the old one for future plans; every signed plan keeps the one it was signed with.
"""

import base64
import binascii
import io

from PIL import Image, ImageOps, UnidentifiedImageError

from apps.core.errors import Rejected
from apps.media.constants import Status
from apps.media.models import MediaAsset

from . import access
from .constants import SIGNATURE_CATEGORY, SIGNATURE_MAX_BYTES, SIGNATURE_MAX_SIDE, SIGNATURE_OWNER

#: Pictures bigger than this many pixels are refused before they are read.
_MAX_PIXELS = 30_000_000


class SignatureRefused(Rejected):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def current(membership) -> MediaAsset | None:
    """The signature this person signs with now, or None."""
    return (
        MediaAsset.objects.filter(
            school_id=membership.school_id, owner_type=SIGNATURE_OWNER, owner_id=str(membership.id),
            category=SIGNATURE_CATEGORY, status=Status.AVAILABLE, deleted_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )


def picture_bytes(asset) -> bytes | None:
    if asset is None:
        return None
    from apps.designs.shared import read_picture

    return read_picture(asset, max_bytes=SIGNATURE_MAX_BYTES)


def view(membership) -> dict:
    """What the person's own "My signature" screen shows."""
    asset = current(membership)
    picture = None
    if asset is not None:
        from apps.designs.shared import data_uri

        picture = data_uri(picture_bytes(asset), max_side=600)
    return {
        "maySign": access.may_sign_any(membership),
        "hasSignature": asset is not None,
        "savedAt": asset.created_at.isoformat() if asset is not None else None,
        "picture": picture,
        "title": access.title_of(membership),
    }


def _decode(raw) -> bytes:
    if not isinstance(raw, str) or not raw.strip():
        raise SignatureRefused("rejected", "Send the signature picture.")
    text = raw.strip()
    if text.startswith("data:"):
        text = text.partition(",")[2]
    if len(text) > SIGNATURE_MAX_BYTES * 4 // 3 + 8:
        raise SignatureRefused("too_large", "That picture is larger than 2 MB. Use a smaller one.")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise SignatureRefused("rejected", "The signature picture could not be read.") from None


def _paper_to_ink(picture: Image.Image) -> Image.Image:
    """A photo or a scan has no transparency: the paper is made transparent and the ink kept."""
    grey = ImageOps.autocontrast(picture.convert("L"), cutoff=1)
    counts = grey.histogram()
    total = sum(counts)
    seen, paper = 0, 255
    for level in range(256):  # the paper is the light that most of the picture has
        seen += counts[level]
        if seen >= total * 0.6:
            paper = level
            break
    clear = max(paper - 30, 40)
    solid = max(clear - 60, 10)

    def alpha(value: int) -> int:
        if value <= solid:
            return 255
        if value >= clear:
            return 0
        return round((clear - value) * 255 / (clear - solid))

    inked = picture.convert("RGBA")
    inked.putalpha(grey.point(alpha))
    return inked


def clean(data: bytes) -> bytes:
    """The picture as it is kept: a transparent PNG cropped to the signature."""
    if len(data) > SIGNATURE_MAX_BYTES:
        raise SignatureRefused("too_large", "That picture is larger than 2 MB. Use a smaller one.")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.format not in ("PNG", "JPEG"):
                raise SignatureRefused("not_a_picture", "Send the signature as a PNG or JPEG picture.")
            if opened.width * opened.height > _MAX_PIXELS:
                raise SignatureRefused("too_large", "That picture is too big. Use a smaller one.")
            opened.load()
            see_through = opened.mode in ("RGBA", "LA", "PA") or "transparency" in opened.info
            picture = ImageOps.exif_transpose(opened)
            picture = picture.convert("RGBA") if see_through else _paper_to_ink(picture.convert("RGB"))
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise SignatureRefused("not_a_picture", "Send the signature as a PNG or JPEG picture.") from None
    box = picture.getchannel("A").point(lambda value: 255 if value > 24 else 0).getbbox()
    if box is None or box[2] - box[0] < 30 or box[3] - box[1] < 8:
        raise SignatureRefused("empty", "There is no signature in that picture. Sign again, larger.")
    pad = max(4, (box[3] - box[1]) // 10)
    picture = picture.crop((
        max(box[0] - pad, 0), max(box[1] - pad, 0),
        min(box[2] + pad, picture.width), min(box[3] + pad, picture.height),
    ))
    picture.thumbnail(SIGNATURE_MAX_SIDE)
    out = io.BytesIO()
    picture.save(out, format="PNG", optimize=True)
    return out.getvalue()


def save(membership, body: dict) -> dict:
    """Keep a new signature for this person. Only someone who signs lesson plans keeps one."""
    if not access.may_sign_any(membership):
        raise SignatureRefused("not_allowed", "Only someone who signs lesson plans keeps a signature here.")
    png = clean(_decode(body.get("picture")))
    from apps.media.generated import store_generated
    from apps.media.uploads import MediaError

    try:
        store_generated(
            membership.school, owner_type=SIGNATURE_OWNER, owner_id=str(membership.id),
            category=SIGNATURE_CATEGORY, file_name="signature.png", data=png, mime_type="image/png",
            made_for=membership,
        )
    except MediaError as error:
        raise SignatureRefused("storage_unavailable", "The signature could not be kept just now. Try again.") from error
    return view(membership)


# -- as a media owner: nobody downloads a signature or adds one through the media service ----------------------------


def _exists(school, owner_id: str) -> bool:
    from django.core.exceptions import ValidationError

    from apps.schools.models import Membership

    try:
        return Membership.objects.filter(school=school, id=owner_id).exists()
    except (ValueError, TypeError, ValidationError):
        return False


def _never(*_args) -> bool:
    return False


def owner_kind():
    from apps.media.registry import OwnerKind

    return OwnerKind(key=SIGNATURE_OWNER, exists=_exists, can_view=_never, can_contribute=_never, can_manage=_never)
