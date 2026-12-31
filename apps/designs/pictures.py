"""Pictures and the QR code, made ready to place in a printed document.

Every picture is read again with Pillow and written out afresh, no larger than it needs to be to print sharply where
it goes, so a 2 MB logo does not make every report card 2 MB. Anything that is not a readable PNG or JPEG is left
out: a missing picture never stops a document printing.
"""

import base64
import io

import segno
from PIL import Image, UnidentifiedImageError

#: Printed sharpness to aim for, in dots per inch.
PRINT_DPI = 300


def pixels_for(millimetres: float, dpi: int = PRINT_DPI) -> int:
    return round(millimetres / 25.4 * dpi)


def data_uri(data: bytes | None, *, max_side: int) -> str | None:
    """`data` as a data: address for an <img>, shrunk so its longer side is at most `max_side`; None if unreadable."""
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("PNG", "JPEG"):
                return None
            image.load()
            keep_png = image.format == "PNG" or image.mode in ("RGBA", "LA", "P")
            if max(image.size) > max_side:
                image.thumbnail((max_side, max_side))
            buffer = io.BytesIO()
            if keep_png:
                image.save(buffer, format="PNG", optimize=True)
                mime = "image/png"
            else:
                image.convert("RGB").save(buffer, format="JPEG", quality=90)
                mime = "image/jpeg"
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    return f"data:{mime};base64,{base64.b64encode(buffer.getvalue()).decode()}"


def qr_data_uri(text: str) -> str:
    """A QR code for `text`, as an SVG data: address. Medium error correction, so a crease or a smudge still scans."""
    return segno.make(text, error="m", micro=False).svg_data_uri(scale=4, border=2, dark="#000000")
