"""Exam sheets as HTML (print.md 5): answer booklets, answer sheets and extra sheets, objective sheets and graph sheets,
drawn from a design (sheet_format.py) and the school's look (look.py). pdf.html_to_pdf turns it into the PDF.

Every page of a sheet is a box of fixed size that hides whatever would run past it, so a sheet always has exactly its
pages, whatever the instructions or names. The ruled lines and graph squares are backgrounds, so hundreds of pages
still draw quickly. An objective sheet's corner marks and answer boxes sit at fixed places: question n is always in
the same spot, so a sheet printed now could be read by a phone's camera later.
"""

from dataclasses import dataclass
from html import escape

from . import templates
from .look import Look
from .sheet_format import RULING_MM

#: The page's content box inside SkulGen's fixed margins (A4, 12 mm all round), less a millimetre so nothing spills.
PAGE_W_MM, PAGE_H_MM = 186.0, 272.0
#: Objective sheets: questions per column and columns per page. Fixed, so every sheet has the same geometry.
ROWS_PER_COLUMN, COLUMNS_PER_PAGE = 25, 4
OPTION_BOX_MM, OPTION_GAP_MM, ROW_MM = 5.0, 1.6, 7.0
CORNER_MM = 5.0


@dataclass(frozen=True)
class Pupil:
    name: str
    admission_number: str
    class_name: str


@dataclass(frozen=True)
class Copy:
    """One copy of a sheet: for a pupil, or blank (None). A booklet's serial number is "" when it has none (a blank
    booklet for the school to photocopy leaves the box empty, so no two booklets can share a number)."""
    pupil: Pupil | None = None
    serial: str = ""
    #: This copy's subject, when copies differ (one set a subject); else the Fill's.
    subject: str = ""


@dataclass(frozen=True)
class Fill:
    """What the boxes say that is the same on every copy: the term line, the subject, the paper's title."""
    term: str = ""
    subject: str = ""
    class_name: str = ""
    paper_title: str = ""
    #: An objective sheet made for a paper: its number of questions and options (else the design's own).
    questions: int | None = None
    options: str | None = None
    extra: bool = False
    sample: bool = False
    #: False leaves an objective sheet's answer boxes and corner marks off, to be stamped on (stamp.py).
    answers: bool = True


def _e(value) -> str:
    return escape(str(value or ""), quote=True)


def _css(look: Look, settings: dict, template: str) -> str:
    main, accent = look.main, look.accent
    band = (
        f".band {{ background: {main}; color: #FFFFFF; padding: 3mm 4mm; border-radius: 2mm; }}"
        if template == "classic"
        else f".band {{ color: {main}; padding: 0 0 2mm 0; border-bottom: 1.2pt solid {main}; }}"
    )
    return f"""
  @page {{ size: A4; margin: 12mm; }}
  html {{ font-family: "SkulGen Noto Sans"; font-size: 9.5pt; color: #1A1A1A; line-height: 1.3; }}
  body {{ margin: 0; }}
  * {{ overflow-wrap: anywhere; box-sizing: border-box; }}
  table {{ border-collapse: collapse; width: 100%; }}
  td, th {{ vertical-align: top; }}
  .page {{ position: relative; width: {PAGE_W_MM}mm; height: {PAGE_H_MM}mm; overflow: hidden; page-break-after: always; }}
  .page:last-child {{ page-break-after: auto; }}
  .page.objective {{ overflow: visible; }}
  {band}
  .head td {{ vertical-align: middle; }}
  .head .logo {{ width: 18mm; padding-right: 3mm; }}
  .head .logo img {{ max-width: 16mm; max-height: 16mm; display: block; }}
  .head .school {{ font-size: 13pt; font-weight: 700; line-height: 1.15; }}
  .head .motto {{ font-size: 8.5pt; margin-top: .6mm; }}
  .head .small {{ font-size: 7.5pt; white-space: pre-line; margin-top: .4mm; }}
  .head .title {{ text-align: right; width: 56mm; }}
  .head .title .name {{ font-size: 12pt; font-weight: 700; }}
  .head .title .when {{ font-size: 8.5pt; margin-top: .6mm; }}
  .strip {{ font-size: 8pt; color: #444; border-bottom: .6pt solid {main}; padding-bottom: 1mm; margin-bottom: 2mm; }}
  .strip td {{ vertical-align: bottom; }}
  .strip .right {{ text-align: right; }}
  .boxes {{ margin-top: 3mm; table-layout: fixed; }}
  .boxes td {{ padding: 1.2mm 2mm 1.2mm 0; }}
  .boxes .label {{ font-size: 7.5pt; color: #555; }}
  .boxes .value {{ border-bottom: .6pt solid #555; min-height: 6mm; height: 6mm; font-weight: 700; font-size: 10pt;
                   white-space: nowrap; overflow: hidden; }}
  .serial {{ margin-top: 2mm; text-align: right; font-size: 9pt; }}
  .serial b {{ font-size: 11pt; letter-spacing: .5pt; }}
  .serial .empty {{ display: inline-block; width: 30mm; border-bottom: .6pt solid #555; }}
  .instructions {{ margin-top: 4mm; padding: 2.5mm 3mm; border: .6pt solid {main}; border-radius: 1.5mm;
                   white-space: pre-line; font-size: 9pt; }}
  .instructions .heading {{ font-weight: 700; color: {main}; }}
  .marks {{ margin-top: 4mm; width: auto; }}
  .marks th {{ background: {accent}; font-weight: 700; padding: 1mm 1.5mm; border: .5pt solid #777; font-size: 8pt;
               white-space: nowrap; text-align: center; }}
  .marks th.side {{ text-align: left; }}
  .marks td {{ border: .5pt solid #777; height: 7mm; width: 12mm; min-width: 12mm; text-align: center; font-size: 8pt; }}
  .marks + .marks {{ margin-top: 2mm; }}
  .caption {{ font-weight: 700; color: {main}; font-size: 8.5pt; }}
  .signs {{ margin-top: 7mm; table-layout: fixed; }}
  .signs td {{ padding: 0 5mm 0 0; }}
  .signs .line {{ border-top: .6pt solid #333; padding-top: 1mm; font-size: 8pt; margin-top: 9mm; }}
  .footer {{ position: absolute; left: 0; right: 0; bottom: 0; z-index: 3; font-size: 8pt; color: #333;
             white-space: pre-line; text-align: center; background: #FFFFFF; padding-right: 22mm; padding-left: 22mm; }}
  .number {{ position: absolute; right: 0; bottom: 0; z-index: 4; font-size: 7.5pt; color: #555; }}
  .cover {{ position: relative; z-index: 2; background: #FFFFFF; margin: 0 -1mm; padding: 0 1mm 2mm 1mm; }}
  .ruled {{ position: absolute; left: 0; right: 0; top: 0; bottom: 7mm; z-index: 1;
            background-image: linear-gradient(to bottom, transparent calc(100% - .3mm), #8FA3B8 calc(100% - .3mm));
            background-size: 100% {RULING_MM[settings.get("ruling", "normal")]}mm; }}
  .ruled .rule {{ position: absolute; top: 0; bottom: 0; left: 24mm; width: 0; border-left: .8pt solid #D05A5A; }}
  .grid {{ position: absolute; left: 0; right: 0; top: 0; bottom: 7mm; z-index: 1; border: .6pt solid #7FA7C9;
           background-image:
             linear-gradient(to right, #7FA7C9 .35pt, transparent .35pt),
             linear-gradient(to bottom, #7FA7C9 .35pt, transparent .35pt),
             linear-gradient(to right, #BFD3E6 .2pt, transparent .2pt),
             linear-gradient(to bottom, #BFD3E6 .2pt, transparent .2pt); }}
  .bubbles {{ position: absolute; left: 0; }}
  .q {{ position: absolute; height: {ROW_MM}mm; white-space: nowrap; }}
  .q .n {{ display: inline-block; width: 8mm; text-align: right; padding-right: 1.5mm; font-weight: 700; font-size: 8pt;
           vertical-align: middle; }}
  .q .o {{ display: inline-block; width: {OPTION_BOX_MM}mm; height: 4mm; margin-right: {OPTION_GAP_MM}mm;
           border: .6pt solid #333; border-radius: .8mm; text-align: center; font-size: 6.5pt; line-height: 4mm;
           vertical-align: middle; color: #555; }}
  .corner {{ position: absolute; width: {CORNER_MM}mm; height: {CORNER_MM}mm; background: #000000; }}
  .score {{ margin-top: 3mm; font-size: 10pt; }}
  .score .box {{ display: inline-block; width: 16mm; border-bottom: .6pt solid #333; }}
  .watermark {{ position: absolute; top: 70mm; left: 0; right: 0; z-index: 1; text-align: center; opacity: .07; }}
  .watermark img {{ width: 110mm; height: 110mm; object-fit: contain; }}
  .watermark .words {{ font-size: 44pt; font-weight: 700; color: {main}; transform: rotate(-30deg); margin-top: 40mm; }}
  .sample {{ position: absolute; top: 120mm; left: 0; right: 0; z-index: 5; text-align: center; font-size: 40pt; font-weight: 700;
             color: #C62828; opacity: .18; transform: rotate(-25deg); }}
"""


def _watermark(look: Look, settings: dict) -> str:
    if settings["watermark"] == "logo" and look.watermark_logo:
        return f'<div class="watermark"><img src="{look.watermark_logo}" alt=""></div>'
    if settings["watermark"] == "schoolName":
        return f'<div class="watermark"><div class="words">{_e(look.school_name)}</div></div>'
    return ""


def _header(look: Look, settings: dict, title: str, fill: Fill) -> str:
    header = settings["header"]
    logo = f'<td class="logo"><img src="{look.logo}" alt=""></td>' if look.logo else ""
    lines = [f'<div class="school">{_e(look.school_name)}</div>']
    if header["motto"] and look.motto:
        lines.append(f'<div class="motto">{_e(look.motto)}</div>')
    if header["address"] and look.address:
        lines.append(f'<div class="small">{_e(look.address)}</div>')
    if header["contacts"] and look.contacts:
        lines.append(f'<div class="small">{_e(" · ".join(look.contacts))}</div>')
    when = _e(fill.paper_title or fill.term)
    return (
        f'<div class="band"><table class="head"><tr>{logo}<td>{"".join(lines)}</td>'
        f'<td class="title"><div class="name">{_e(title)}</div><div class="when">{when}</div></td></tr></table></div>'
    )


def _boxes(settings: dict, fill: Fill, copy: Copy, *, extra: bool = False, serial_box: bool = False) -> str:
    """The boxes the pupil fills in, with what is already known printed in them."""
    wanted = settings["candidate"]
    pupil = copy.pupil
    cells = []
    if wanted["name"] or extra:
        cells.append(("Name", pupil.name if pupil else "", 3))
    if wanted["admissionNumber"] or extra:
        cells.append(("Admission No.", pupil.admission_number if pupil else "", 2))
    if extra:
        cells.append(("Booklet No.", "", 1))
    else:
        if wanted["class"]:
            cells.append(("Class", (pupil.class_name if pupil else "") or fill.class_name, 1))
        if wanted["subject"]:
            cells.append(("Subject", copy.subject or fill.subject, 2))
        if wanted["date"]:
            cells.append(("Date", "", 1))
        if wanted["term"]:
            cells.append(("Term", fill.term, 2))
    rows, row, width = [], [], 0
    for label, value, span in cells:
        if width + span > 6:
            rows.append(row)
            row, width = [], 0
        row.append(f'<td colspan="{span}"><div class="label">{label}</div><div class="value">{_e(value)}</div></td>')
        width += span
    if row:
        rows.append(row)
    body = "".join(f"<tr>{''.join(r)}</tr>" for r in rows)
    serial = ""
    if serial_box:
        serial = (
            f'<div class="serial">Booklet No. <b>{_e(copy.serial)}</b></div>' if copy.serial
            else '<div class="serial">Booklet No. <span class="empty">&nbsp;</span></div>'
        )
    return f'{serial}<table class="boxes"><colgroup>{"<col>" * 6}</colgroup>{body}</table>'


def _instructions(settings: dict) -> str:
    words = settings["instructions"]
    if not words:
        return ""
    return f'<div class="instructions"><span class="heading">Instructions</span>\n{_e(words)}</div>'


def _marks_table(settings: dict) -> str:
    rows = settings.get("marksTable", 0)
    if not rows:
        return ""
    per_line = 10
    blocks = []
    for start in range(0, rows, per_line):
        numbers = list(range(start + 1, min(rows, start + per_line) + 1))
        total = "<th>Total</th>" if start + per_line >= rows else ""
        total_cell = "<td></td>" if total else ""
        blocks.append(
            '<table class="marks"><tr><th class="side">Question</th>'
            + "".join(f"<th>{n}</th>" for n in numbers) + total
            + '</tr><tr><th class="side">Marks</th>' + "".join("<td></td>" for _ in numbers) + total_cell
            + "</tr></table>"
        )
    return '<div class="caption" style="margin-top:5mm">For the examiner only</div>' + "".join(blocks)


def _signatures(settings: dict) -> str:
    lines = settings.get("signatureLines") or {}
    cells = [
        f'<td><div class="line">{label}</div></td>'
        for key, label in (("invigilator", "Invigilator's signature"), ("examiner", "Examiner's signature"))
        if lines.get(key)
    ]
    return f'<table class="signs"><tr>{"".join(cells)}</tr></table>' if cells else ""


def _footer(settings: dict) -> str:
    return f'<div class="footer">{_e(settings["footer"])}</div>' if settings["footer"] else ""


def _page(inner: str, *, number: str = "", extra: str = "", kind: str = "") -> str:
    tag = f'<div class="number">{_e(number)}</div>' if number else ""
    return f'<div class="page{" " + kind if kind else ""}">{extra}{inner}{tag}</div>'


def _strip(look: Look, settings: dict, title: str, copy: Copy, right: str) -> str:
    """The small line across the top of a booklet's inner page: whose it is, if it comes loose."""
    who = copy.pupil.admission_number or copy.pupil.name if copy.pupil else ""
    left = f"{_e(look.school_name)} · {_e(title)}"
    return (
        f'<table class="strip"><tr><td>{left}</td><td class="right">{_e(right)}'
        f'{" · " + _e(who) if who else ""}</td></tr></table>'
    )


def _ruled(settings: dict) -> str:
    """Lines behind the whole page: the cover (what is written at the top) hides them where it is."""
    rule = '<div class="rule"></div>' if settings.get("margin") else ""
    return f'<div class="ruled">{rule}</div>'


def _cover(inner: str) -> str:
    return f'<div class="cover">{inner}</div>'


# -- each kind of sheet --------------------------------------------------------------------------------------------


def _booklet(look, settings, template, fill: Fill, copy: Copy, marks: str) -> list[str]:
    title = settings["title"]
    pages = settings["pages"]
    cover = (
        _header(look, settings, title, fill)
        + _boxes(settings, fill, copy, serial_box=True)
        + _instructions(settings) + _marks_table(settings) + _signatures(settings) + _footer(settings)
    )
    out = [_page(cover, number=f"Page 1 of {pages}", extra=marks)]
    serial = f"Booklet No. {copy.serial}" if copy.serial else ""
    for n in range(2, pages + 1):
        out.append(_page(
            _ruled(settings) + _cover(_strip(look, settings, title, copy, serial)), number=f"Page {n} of {pages}",
            extra=marks,
        ))
    return out


def _answer_sheet(look, settings, template, fill: Fill, copy: Copy, marks: str) -> list[str]:
    title = "Extra Sheet" if fill.extra else settings["title"]
    front = _ruled(settings) + _cover(
        _header(look, settings, title, fill)
        + _boxes(settings, fill, copy, extra=fill.extra)
        + ("" if fill.extra else _instructions(settings) + _marks_table(settings) + _signatures(settings))
    )
    back = _ruled(settings) + _cover(_strip(look, settings, title, copy, "Side 2"))
    return [_page(front, number="Side 1", extra=marks), _page(back, number="Side 2", extra=marks)]


def objective_layout(questions: int, options: str) -> list[list[tuple[int, float, float]]]:
    """Where each question's row starts on each page, in millimetres from the top left of the answer area: fixed by
    the question's number alone."""
    width = 8.0 + len(options) * (OPTION_BOX_MM + OPTION_GAP_MM)
    gap = (PAGE_W_MM - COLUMNS_PER_PAGE * width) / max(COLUMNS_PER_PAGE - 1, 1)
    per_page = ROWS_PER_COLUMN * COLUMNS_PER_PAGE
    pages = []
    for first in range(1, questions + 1, per_page):
        rows = []
        for n in range(first, min(questions, first + per_page - 1) + 1):
            index = n - first
            column, row = divmod(index, ROWS_PER_COLUMN)
            rows.append((n, column * (width + gap), row * ROW_MM))
        pages.append(rows)
    return pages


#: Where an objective sheet's answer area starts, from the top of the page: the same on every page of every sheet.
ANSWERS_TOP_MM = 90.0


#: The corner marks sit in the page's margin, 5 mm from the paper's edges, clear of everything printed.
CORNER_FROM_CONTENT_MM = -7.0


def _corners() -> str:
    at = f"{CORNER_FROM_CONTENT_MM}mm"
    return "".join(
        f'<div class="corner" style="{v}:{at};{h}:{at}"></div>' for v in ("top", "bottom") for h in ("left", "right")
    )


def _answer_area(rows, options: str) -> str:
    cells = "".join(
        f'<div class="q" style="left:{x:.2f}mm;top:{y:.2f}mm"><span class="n">{n}</span>'
        + "".join(f'<span class="o">{letter}</span>' for letter in options) + "</div>"
        for n, x, y in rows
    )
    return f'<div class="bubbles" style="top:{ANSWERS_TOP_MM}mm;width:{PAGE_W_MM}mm">{cells}</div>' + _corners()


def _objective(look, settings, template, fill: Fill, copy: Copy, marks: str) -> list[str]:
    title = settings["title"]
    questions = fill.questions or settings["questions"]
    options = fill.options or settings["options"]
    out = []
    layout = objective_layout(questions, options)
    for page_number, rows in enumerate(layout, start=1):
        if page_number == 1:
            score = (
                f'<div class="score">Score: <span class="box">&nbsp;</span> out of {questions}</div>'
                if settings["scoreBox"] else ""
            )
            head = _header(look, settings, title, fill) + _boxes(settings, fill, copy) + _instructions(settings) + score
        else:
            only_whose = {**{key: False for key in settings["candidate"]},
                          **{key: settings["candidate"][key] for key in ("name", "admissionNumber")}}
            head = _strip(look, settings, title, copy, f"Questions {rows[0][0]} to {rows[-1][0]}") + _boxes(
                {**settings, "candidate": only_whose}, fill, copy,
            )
        area = _answer_area(rows, options) if fill.answers else ""
        inner = (
            f'<div style="position:absolute;top:0;left:0;right:0;height:{ANSWERS_TOP_MM - 3}mm;overflow:hidden">'
            f"{head}</div>" + area + _footer(settings)
        )
        out.append(_page(inner, number=f"Page {page_number} of {len(layout)}", extra=marks, kind="objective"))
    return out


def answers_only(design: dict, look: Look, fill: Fill = Fill()) -> str:
    """An objective sheet's answer boxes and corner marks alone, a page for each page of the sheet: drawn once and
    stamped on every pupil's copy (stamp.py)."""
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    layout = objective_layout(fill.questions or settings["questions"], fill.options or settings["options"])
    pages = "".join(
        _page(_answer_area(rows, fill.options or settings["options"]), kind="objective") for rows in layout
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<style>{_css(look, settings, template.key)}</style></head><body>{pages}</body></html>"
    )


def _graph(look, settings, template, fill: Fill, copy: Copy, marks: str) -> list[str]:
    grid = settings["grid"]
    inner = (
        f'<div class="grid" style="background-size: 10mm 10mm, 10mm 10mm, {grid} {grid}, {grid} {grid}"></div>'
        + _cover(_header(look, settings, settings["title"], fill) + _boxes(settings, fill, copy)
                 + (_instructions(settings) if settings["instructions"] else ""))
    )
    return [_page(inner, extra=marks)]


_DRAW = {
    "answer_booklet": _booklet,
    "answer_sheet": _answer_sheet,
    "objective_sheet": _objective,
    "graph_sheet": _graph,
}


def pages_per_copy(design: dict, fill: Fill | None = None) -> int:
    settings = design["settings"]
    product = design["product"]
    if product == "answer_booklet":
        return settings["pages"]
    if product == "answer_sheet":
        return 2
    if product == "objective_sheet":
        questions = (fill.questions if fill else None) or settings["questions"]
        per_page = ROWS_PER_COLUMN * COLUMNS_PER_PAGE
        return -(-questions // per_page)
    return 1


def build(design: dict, look: Look, copies: list[Copy], fill: Fill = Fill()) -> str:
    """The HTML of these copies of the sheet, one after another, each with all its pages in reading order."""
    settings = design["settings"]
    template = templates.get(design["product"], design["template"])
    draw = _DRAW[design["product"]]
    marks = _watermark(look, settings) + ('<div class="sample">SAMPLE</div>' if fill.sample else "")
    pages = []
    for copy in copies or [Copy()]:
        pages += draw(look, settings, template.key, fill, copy, marks)
    title = _e(settings["title"])
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{_css(look, settings, template.key)}</style></head><body>{''.join(pages)}</body></html>"
    )
