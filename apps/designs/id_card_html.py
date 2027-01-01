"""Student ID cards as HTML (print.md 5), drawn from a design (id_card_format.py) and the school's look (look.py).
pdf.html_to_pdf turns it into the PDF.

A card is the bank-card size, 85.6 x 53.98 mm (ISO/IEC 7810 ID-1), across or upright. Three layouts:

- `sheet`: A4 pages of cards to cut out, ten across-cards or nine upright ones a page, each outlined to cut along.
  With a back, each page of fronts is followed by a page of backs placed as mirror images, so printing both sides
  (flipped on the long edge) puts every back behind its front.
- `single`: one side a page, with 3 mm of bleed all round, for plastic card printers: the front, then its back.
- `preview`: the front and back side by side, for the design screen.

Every side is a box of fixed size that hides whatever would run past it, so a long name never pushes anything off
the card.
"""

from dataclasses import dataclass
from html import escape

from . import templates
from .look import Look

CARD_LONG_MM, CARD_SHORT_MM = 85.6, 53.98
BLEED_MM = 3.0
#: Nothing that must be read is nearer the card's edge than this.
SAFE_MM = 3.0
LAYOUTS = ("sheet", "single")
#: (columns, rows) on an A4 page, and the gaps between cards.
SHEET_GRID = {"landscape": (2, 5), "portrait": (3, 3)}
COLUMN_GAP_MM, ROW_GAP_MM = 6.0, 3.0
A4_W_MM, A4_H_MM = 210.0, 297.0
#: How deep the coloured band across the top is (the school's name and logo), and the strip along the foot.
BAND_MM = {"landscape": 12.8, "portrait": 18.8, "back": 7.0}
FOOT_MM = 1.8


@dataclass(frozen=True)
class Card:
    """One pupil's card: what it says, and its check code (pictures.qr_data_uri) once issued."""
    name: str
    class_name: str
    admission_number: str
    student_code: str
    #: "31 July 2027".
    valid_until: str
    #: The passport photograph as a data: address, or None (a box to paste one into is drawn).
    photo: str | None = None
    qr: str | None = None


def size(orientation: str) -> tuple[float, float]:
    """(width, height) of a card, in millimetres."""
    return (CARD_LONG_MM, CARD_SHORT_MM) if orientation == "landscape" else (CARD_SHORT_MM, CARD_LONG_MM)


def per_page(orientation: str) -> int:
    columns, rows = SHEET_GRID[orientation]
    return columns * rows


def _e(value) -> str:
    return escape(str(value or ""), quote=True)


def _name_pt(name: str) -> float:
    length = len(name)
    return 9.5 if length <= 18 else 8.5 if length <= 26 else 7.5 if length <= 34 else 6.8


# -- the two sides -------------------------------------------------------------------------------------------------


def _qr(card: Card, mm: float) -> str:
    if card.qr:
        return f'<img class="qr" src="{card.qr}" style="width:{mm}mm;height:{mm}mm" alt="">'
    return f'<div class="qr none" style="width:{mm}mm;height:{mm}mm">QR code</div>'


def _rows(card: Card, settings: dict) -> str:
    fields = settings["fields"]
    rows = []
    if fields["class"] and card.class_name:
        rows.append(("Class", card.class_name))
    if fields["admissionNumber"] and card.admission_number:
        rows.append(("Admission No.", card.admission_number))
    if fields["studentCode"] and card.student_code:
        rows.append(("Student ID", card.student_code))
    rows.append(("Valid until", card.valid_until))
    return "".join(
        f'<div class="row"><span class="label">{_e(label)}</span><span class="value">{_e(value)}</span></div>'
        for label, value in rows
    )


def _signature(look: Look) -> str:
    if not look.signatures:
        return ""
    signature = look.signatures[0]
    picture = f'<img src="{signature.picture}" alt="">' if signature.picture else '<div class="blank"></div>'
    return f'<div class="sign">{picture}<div class="caption">{_e(signature.caption)}</div></div>'


def _header(look: Look, settings: dict, *, centred: bool) -> str:
    header = settings["header"]
    logo = f'<img class="logo" src="{look.logo}" alt="">' if header["logo"] and look.logo else ""
    motto = f'<div class="motto">{_e(look.motto)}</div>' if header["motto"] and look.motto else ""
    words = f'<div class="words"><div class="cell"><div class="school">{_e(look.school_name)}</div>{motto}</div></div>'
    return f'<div class="head{" centred" if centred else ""}{" with-logo" if logo else ""}">{logo}{words}</div>'


def _photo(card: Card, settings: dict) -> str:
    if not settings["photo"]:
        return ""
    inside = f'<img src="{card.photo}" alt="">' if card.photo else '<span>Photo</span>'
    return f'<div class="photo">{inside}</div>'


def front(card: Card, look: Look, settings: dict, *, bleed: float = 0.0) -> str:
    orientation = settings["orientation"]
    width, height = size(orientation)
    qr_here = not settings["back"]["show"]
    watermark = (
        f'<div class="watermark"><img src="{look.watermark_logo}" alt=""></div>'
        if settings["watermark"] == "logo" and look.watermark_logo else ""
    )
    name = f'<div class="name" style="font-size:{_name_pt(card.name)}pt">{_e(card.name)}</div>'
    title = f'<div class="title">{_e(settings["title"])}</div>'
    classes = f'front {orientation} photo-{settings["photoPosition"]}'
    classes += " no-photo" if not settings["photo"] else ""
    classes += " qr-front" if qr_here else ""
    body = (
        f'{watermark}{_header(look, settings, centred=orientation == "portrait")}{_photo(card, settings)}'
        f'<div class="details">{title}{name}<div class="rows">{_rows(card, settings)}</div></div>'
        f'{_signature(look)}{_qr(card, 12.0) if qr_here else ""}'
    )
    return _side(classes, width, height, bleed, body)


def back(card: Card, look: Look, settings: dict, *, bleed: float = 0.0) -> str:
    orientation = settings["orientation"]
    width, height = size(orientation)
    shown = settings["back"]
    lines = []
    if settings["backText"]:
        lines.append(f'<div class="text">{_e(settings["backText"])}</div>')
    lines.append(f'<div class="school">{_e(look.school_name)}</div>')
    if shown["address"] and look.address:
        lines.append(f'<div class="small">{_e(look.address)}</div>')
    if shown["contacts"] and look.contacts:
        lines.append(f'<div class="small">{_e(" · ".join(look.contacts))}</div>')
    body = (
        f'<div class="strip"><span>{_e(look.school_name)}</span></div>'
        f'<div class="check">{_qr(card, 20.0)}<div class="caption">Scan to check this card</div></div>'
        f'<div class="about">{"".join(lines)}</div>'
    )
    return _side(f"back {orientation}", width, height, bleed, body)


def _side(classes: str, width: float, height: float, bleed: float, body: str) -> str:
    """A side of a card: `bleed` mm of its colour past the trim all round, and the card itself inside."""
    band = BAND_MM["back" if classes.startswith("back") else classes.split()[1]]
    return (
        f'<div class="side {classes}" style="width:{width + 2 * bleed}mm;height:{height + 2 * bleed}mm">'
        f'<div class="band" style="height:{bleed + band}mm"></div>'
        f'<div class="foot" style="height:{bleed + FOOT_MM}mm"></div>'
        f'<div class="card" style="left:{bleed}mm;top:{bleed}mm;width:{width}mm;height:{height}mm">{body}</div></div>'
    )


# -- pages ---------------------------------------------------------------------------------------------------------


def build(design: dict, look: Look, cards: list[Card], *, layout: str) -> str:
    """The HTML of these cards in one of LAYOUTS, or "preview" (the first card, front and back side by side)."""
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    orientation = settings["orientation"]
    has_back = settings["back"]["show"]
    width, height = size(orientation)
    pages = []
    if layout == "preview":
        card = cards[0]
        sides = [("Front", front(card, look, settings))] + ([("Back", back(card, look, settings))] if has_back else [])
        page_w = 14 + len(sides) * (width + 10)
        page_h = height + 26
        pages.append(
            '<div class="page preview">' + "".join(
                f'<div class="shown" style="width:{width}mm"><div class="which">{label}</div>{side}</div>'
                for label, side in sides
            ) + '<div class="sample">SAMPLE - not a real pupil\'s card</div></div>'
        )
    elif layout == "single":
        page_w, page_h = width + 2 * BLEED_MM, height + 2 * BLEED_MM
        for card in cards:
            pages.append(f'<div class="page">{front(card, look, settings, bleed=BLEED_MM)}</div>')
            if has_back:
                pages.append(f'<div class="page">{back(card, look, settings, bleed=BLEED_MM)}</div>')
    elif layout == "sheet":
        page_w, page_h = A4_W_MM, A4_H_MM
        columns, rows = SHEET_GRID[orientation]
        left = (A4_W_MM - columns * width - (columns - 1) * COLUMN_GAP_MM) / 2
        top = (A4_H_MM - rows * height - (rows - 1) * ROW_GAP_MM) / 2
        count = columns * rows
        for start in range(0, len(cards), count):
            chunk = cards[start:start + count]
            for side, mirrored in ((front, False), (back, True)) if has_back else ((front, False),):
                placed = []
                for index, card in enumerate(chunk):
                    row, column = divmod(index, columns)
                    if mirrored:  # flipped on the long edge, the back of a card is in the opposite column
                        column = columns - 1 - column
                    x = left + column * (width + COLUMN_GAP_MM)
                    y = top + row * (height + ROW_GAP_MM)
                    placed.append(
                        f'<div class="slot" style="left:{x:.2f}mm;top:{y:.2f}mm;width:{width}mm;height:{height}mm">'
                        f'{side(card, look, settings)}</div>'
                    )
                pages.append(f'<div class="page">{"".join(placed)}</div>')
    else:
        raise ValueError(f"unknown ID card layout {layout!r}")
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{_css(look, template.key, page_w, page_h)}</style>'
        f'</head><body>{"".join(pages)}</body></html>'
    )


def _css(look: Look, template: str, page_w: float, page_h: float) -> str:
    main, accent = look.main, look.accent
    if template == "classic":
        colours = (f".band {{ background: {main}; }} .foot {{ background: {accent}; }} "
                   f".head .school, .head .motto, .back .strip {{ color: #FFFFFF; }}")
    else:
        colours = (f".band {{ background: #FFFFFF; }} .foot {{ background: {main}; }} "
                   f".head, .back .strip {{ border-bottom: .25mm solid {main}; }} "
                   f".head .school, .back .strip {{ color: {main}; }} .head .motto {{ color: #333333; }}")
    s = SAFE_MM
    return f"""
  @page {{ size: {page_w:.2f}mm {page_h:.2f}mm; margin: 0; }}
  html {{ font-family: "SkulGen Noto Sans"; color: #1A1A1A; line-height: 1.2; }}
  body {{ margin: 0; }}
  * {{ box-sizing: border-box; }}
  .name, .head .school, .back .about {{ overflow-wrap: anywhere; }}
  .page {{ position: relative; width: {page_w:.2f}mm; height: {page_h:.2f}mm; overflow: hidden; page-break-after: always; }}
  .page:last-child {{ page-break-after: auto; }}
  .slot {{ position: absolute; outline: .2mm solid #BBBBBB; }}
  .side {{ position: relative; overflow: hidden; background: #FFFFFF; }}
  .card {{ position: absolute; overflow: hidden; }}
  .band, .foot {{ position: absolute; left: 0; right: 0; }}
  .band {{ top: 0; }}
  .foot {{ bottom: 0; }}
  {colours}
  .head {{ position: absolute; left: {s}mm; right: {s}mm; top: 1.5mm; height: 9.8mm; overflow: hidden; }}
  .head .logo {{ position: absolute; left: 0; top: .1mm; width: 9.6mm; height: 9.6mm; object-fit: contain; }}
  .head .words {{ position: absolute; left: 0; right: 0; top: 0; bottom: 0; display: table; }}
  .head.with-logo .words {{ left: 11.6mm; }}
  .head .cell {{ display: table-cell; vertical-align: middle; height: 9.8mm; }}
  .head .school {{ font-size: 7pt; font-weight: 700; line-height: 1.15; max-height: 5.8mm; overflow: hidden; }}
  .head .motto {{ font-size: 5.2pt; font-style: italic; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .portrait .head {{ top: 1.3mm; height: 16.6mm; text-align: center; }}
  .portrait .head .logo {{ left: 50%; margin-left: -4mm; width: 8mm; height: 8mm; }}
  .portrait .head .words, .portrait .head.with-logo .words {{ left: 0; top: 0; }}
  .portrait .head.with-logo .words {{ top: 8.5mm; }}
  .portrait .head .cell {{ height: auto; vertical-align: top; }}
  .portrait .head:not(.with-logo) .cell {{ height: 16.6mm; vertical-align: middle; }}
  .portrait .head .school {{ font-size: 6.1pt; max-height: 5mm; }}
  .photo {{ position: absolute; top: 15mm; width: 21mm; height: 26mm; border: .3mm solid {main}; background: #F0F2F5;
            overflow: hidden; text-align: center; }}
  .photo img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .photo span {{ display: block; margin-top: 11mm; font-size: 5.5pt; color: #777777; }}
  .photo-left .photo {{ left: {s}mm; }}
  .photo-right .photo {{ right: {s}mm; }}
  .details {{ position: absolute; top: 14.4mm; bottom: {s + 0.6}mm; overflow: hidden; }}
  .photo-left .details {{ left: 27mm; right: {s}mm; }}
  .photo-right .details {{ left: {s}mm; right: 27mm; }}
  .no-photo .details {{ left: {s}mm; right: {s}mm; }}
  .title {{ font-size: 5.6pt; font-weight: 700; letter-spacing: .5pt; text-transform: uppercase; color: {main};
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .name {{ font-weight: 700; line-height: 1.12; max-height: 2.3em; overflow: hidden; margin: .5mm 0 .9mm 0; }}
  .rows {{ font-size: 6.6pt; }}
  .row {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.32; }}
  .row .label {{ color: #555555; font-size: 5.4pt; display: inline-block; width: 15.5mm; }}
  .row .value {{ font-weight: 700; }}
  .qr-front .rows {{ margin-right: 13.5mm; }}
  .sign {{ position: absolute; bottom: {s + 0.2}mm; width: 20mm; text-align: center; background: #FFFFFF; }}
  .photo-left .sign {{ right: {s}mm; }}
  .photo-right .sign, .no-photo .sign {{ left: {s}mm; }}
  .qr-front.photo-left .sign, .qr-front.no-photo .sign {{ right: 16.5mm; left: auto; }}
  .qr-front.photo-right .sign {{ left: 16.5mm; }}
  .sign img {{ max-width: 18mm; max-height: 6mm; display: block; margin: 0 auto; }}
  .sign .blank {{ height: 6mm; }}
  .sign .caption {{ font-size: 5pt; border-top: .2mm solid #555555; color: #333333; }}
  .qr {{ display: block; background: #FFFFFF; }}
  .qr.none {{ border: .3mm dashed #999999; color: #777777; font-size: 5pt; text-align: center; padding-top: 4mm; }}
  .front .card > .qr {{ position: absolute; right: {s}mm; bottom: {s}mm; }}
  .photo-right .card > .qr {{ right: auto; left: {s}mm; }}
  .watermark {{ position: absolute; left: 0; right: 0; top: 14mm; bottom: 2.5mm; text-align: center; opacity: .09; }}
  .watermark img {{ height: 100%; max-width: 100%; object-fit: contain; }}
  .portrait .photo {{ top: 20.4mm; left: 50%; right: auto; margin-left: -11mm; width: 22mm; height: 27mm; }}
  .portrait .details {{ top: 48.8mm; left: {s}mm; right: {s}mm; text-align: center; }}
  .portrait.no-photo .details {{ top: 21mm; }}
  .portrait .row .label {{ width: auto; margin-right: 1.2mm; }}
  .portrait .sign {{ left: {s}mm; right: auto; }}
  .portrait.qr-front .rows {{ margin-right: 0; }}
  .portrait.qr-front .details {{ bottom: 16mm; }}
  .portrait .card > .qr, .portrait.photo-right .card > .qr {{ left: auto; right: {s}mm; }}
  .back .strip {{ position: absolute; left: {s}mm; right: {s}mm; top: 1.3mm; height: 4.4mm; font-size: 6pt;
                  font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .back .check {{ position: absolute; width: 22mm; text-align: center; }}
  .back .check .qr {{ margin: 0 auto; }}
  .back .check .caption {{ font-size: 5pt; color: #333333; margin-top: .4mm; }}
  .back .about {{ position: absolute; overflow: hidden; font-size: 5.8pt; }}
  .back .about .text {{ white-space: pre-line; margin-bottom: 1.2mm; }}
  .back .about .school {{ font-weight: 700; font-size: 6.2pt; color: {main}; }}
  .back .about .small {{ font-size: 5.4pt; color: #333333; }}
  .back.landscape .check {{ right: {s - 1}mm; top: 10mm; }}
  .back.landscape .about {{ left: {s}mm; right: 28mm; top: 10mm; bottom: 4.5mm; }}
  .back.portrait .check {{ left: 50%; margin-left: -11mm; top: 11mm; }}
  .back.portrait .about {{ left: {s}mm; right: {s}mm; top: 37mm; bottom: 5mm; text-align: center; }}
  .page.preview .shown {{ position: relative; display: inline-block; vertical-align: top; margin: 0 0 0 10mm; top: 8mm; }}
  .page.preview .shown .which {{ font-size: 8pt; font-weight: 700; color: #555555; margin-bottom: 1.5mm; }}
  .page.preview .shown .side {{ outline: .2mm solid #BBBBBB; }}
  .page.preview .sample {{ position: absolute; left: 0; right: 0; bottom: 4mm; text-align: center; font-size: 8pt;
                           font-weight: 700; color: #B3261E; }}
"""
