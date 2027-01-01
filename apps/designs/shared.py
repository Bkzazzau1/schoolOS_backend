"""What other features may use from designs to print their own documents (question papers, apps/papers): the school's
printed header from its brand kit, pictures made ready for print, the PDF renderer, and exam sheets (a paper's
objective answer sheet). Nothing else here is for other features.
"""

from dataclasses import dataclass

from . import brand_kit, colours, pdf, pictures, sheets
from .look import _appearance, _read, _small_logo

RendererUnavailable = pdf.RendererUnavailable
available = pdf.available
html_to_pdf = pdf.html_to_pdf
render = pdf.render
data_uri = pictures.data_uri
pixels_for = pictures.pixels_for
#: Exam sheets as one PDF (sheets.make): for a paper, product "objective_sheet" with its questions and options.
exam_sheets = sheets.make
ExamSheets = sheets.Sheets
MAX_SHEET_QUESTIONS = sheets.MAX_QUESTIONS


@dataclass(frozen=True)
class Header:
    school_name: str
    motto: str
    address: str
    contacts: tuple[str, ...]
    #: The school's main colour, as #rrggbb.
    main: str
    #: The logo as a data: address, or None.
    logo: str | None


def school_header(school, *, logo_mm: float = 22) -> Header:
    kit = brand_kit.read(school)
    appearance = _appearance(school)
    main, _accent = colours.school_colours(appearance)
    print_logo = brand_kit.print_logo(school)
    logo_bytes = (_read(print_logo) if print_logo is not None else None) or _small_logo(appearance)
    logo = pictures.data_uri(logo_bytes, max_side=pictures.pixels_for(logo_mm)) if logo_bytes else None
    return Header(
        school_name=school.name,
        motto=kit.get("motto", ""),
        address=kit.get("address", ""),
        contacts=tuple(value for value in (kit.get("phone"), kit.get("email"), kit.get("website")) if value),
        main=main,
        logo=logo,
    )


def read_picture(asset, *, max_bytes: int = 8 * 1024 * 1024) -> bytes | None:
    """A stored picture's bytes, or None when it cannot be read just now."""
    from apps.media.storage import get_storage
    from apps.media.storage.base import MediaStorageError

    try:
        return get_storage().read_bytes(asset.storage_key, max_bytes=max_bytes)
    except MediaStorageError:
        return None
