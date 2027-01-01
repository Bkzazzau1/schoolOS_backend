"""The printed question paper and its marking scheme, as HTML for WeasyPrint (pdf.py makes the PDF).

The paper: the school's header from its brand kit, the paper's details, lines for the candidate, the instructions,
then each section and its questions, "Page 1 of 4" at the foot of every page, "Turn over" on all but the last and
"End of paper" after the last question. The marking scheme: the same header marked "not for pupils", every answer,
its marks and the teacher's guide. Neither is ever the other: a pupil's copy has no answers in it.
"""

from html import escape

from . import content, markup
from .constants import PICTURE_WIDTHS_MM, PaperKind, QuestionType

_LETTERS = "ABCDEFGHIJKLMNO"


class Pictures:
    """The paper's pictures as data: addresses, by file id, and the maths drawn at the paper's type size."""

    def __init__(self, pictures: dict[str, str], draw_maths, size_pt: float):
        self.pictures = pictures
        self.draw_maths = draw_maths
        self.size_pt = size_pt


def _time_allowed(minutes: int) -> str:
    if not minutes:
        return ""
    hours, rest = divmod(minutes, 60)
    words = []
    if hours:
        words.append(f"{hours} hour{'s' if hours > 1 else ''}")
    if rest:
        words.append(f"{rest} minute{'s' if rest > 1 else ''}")
    return " ".join(words)


def number(value) -> str:
    """Marks as printed: 2, 2½, ½."""
    if value is None:
        return ""
    whole = int(value)
    if float(value).is_integer():
        return str(whole)
    return f"{whole}½" if whole else "½"


def _marks_text(value) -> str:
    if value is None:
        return ""
    return f"{number(value)} mark{'' if value == 1 else 's'}"


def rich(text: str, look: Pictures, *, answers: list[str] | None = None) -> str:
    """The words of a question as HTML: bold, italic, underlined, maths drawn, blanks as lines (with their answers
    written in on the marking scheme)."""
    out = []
    for piece in markup.pieces(text):
        kind = piece["t"]
        if kind == "br":
            out.append("<br>")
            continue
        if kind == "blank":
            number = piece["n"]
            if answers is not None:
                answer = answers[number - 1] if number - 1 < len(answers) else ""
                out.append(f'<span class="blank filled">{rich(answer, look)}</span>')
            else:
                out.append('<span class="blank"></span>')
            continue
        if kind == "maths":
            drawn = look.draw_maths(piece["v"], look.size_pt)
            html = (
                f'<img class="maths" alt="" src="{drawn.uri}" style="width:{drawn.width_pt:.2f}pt;'
                f'height:{drawn.height_pt:.2f}pt;vertical-align:-{drawn.depth_pt:.2f}pt">'
                if drawn is not None else f'<code>{escape(piece["v"])}</code>'
            )
        else:
            html = escape(piece["v"])
        for flag, tag in (("u", "u"), ("i", "i"), ("b", "b")):
            if piece.get(flag):
                html = f"<{tag}>{html}</{tag}>"
        out.append(html)
    return "".join(out)


def _table(rows, look: Pictures) -> str:
    if not rows:
        return ""
    head = "".join(f"<th>{rich(cell, look)}</th>" for cell in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{rich(cell, look)}</td>" for cell in row) + "</tr>" for row in rows[1:])
    return f'<table class="qtable"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _picture(picture, look: Pictures) -> str:
    if not picture:
        return ""
    uri = look.pictures.get(picture["asset"])
    if not uri:
        return '<div class="picture missing">(picture not available)</div>'
    width = PICTURE_WIDTHS_MM[picture["size"]]
    return f'<div class="picture"><img alt="" src="{uri}" style="max-width:{width}mm;max-height:{width * 1.2:.0f}mm"></div>'


def _space(space) -> str:
    if not space or space["kind"] == "none":
        return ""
    if space["kind"] == "lines":
        return '<div class="lines">' + '<div class="line"></div>' * space["lines"] + "</div>"
    return f'<div class="graph" style="height:{space["cm"]}cm"></div>'


def _options(question, look: Pictures, *, answer_shown: bool) -> str:
    options = question["options"]
    plain = [markup.plain(option) for option in options]
    longest = max((len(p) for p in plain), default=0)
    has_maths = any(markup.maths_in(option) for option in options)
    columns = 4 if longest <= 14 and not has_maths and len(options) <= 4 else 2 if longest <= 34 else 1
    cells = []
    for index, option in enumerate(options):
        right = answer_shown and question.get("answer") == index
        cells.append(
            f'<td class="option{" right" if right else ""}"><span class="letter">{_LETTERS[index]}.</span> '
            f"{rich(option, look)}</td>"
        )
    rows = ["".join(cells[i:i + columns]) for i in range(0, len(cells), columns)]
    return '<table class="options">' + "".join(f"<tr>{row}</tr>" for row in rows) + "</table>"


def _matching(question, look: Pictures) -> str:
    left, right = question["left"], question["right"]
    rows = []
    for index in range(max(len(left), len(right))):
        a = f"<td class='num'>{index + 1}.</td><td>{rich(left[index], look)}</td>" if index < len(left) else "<td></td><td></td>"
        b = (f"<td class='num'>{_LETTERS[index]}.</td><td>{rich(right[index], look)}</td>"
             if index < len(right) else "<td></td><td></td>")
        rows.append(f"<tr>{a}<td class='gap'></td>{b}</tr>")
    return ('<table class="matching"><thead><tr><th colspan="2">Column A</th><th class="gap"></th>'
            f'<th colspan="2">Column B</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')


def _marks_note(value) -> str:
    return f'<span class="qmarks">[{_marks_text(value)}]</span>' if value is not None else ""


def _part(part, index, depth, look: Pictures, *, scheme: bool) -> str:
    label = content.part_label(index, depth)
    inner = [f'<div class="ptext">{rich(part["text"], look)}', "" if part["parts"] else _marks_note(part["marks"]), "</div>"]
    inner += [_table(part["table"], look), _picture(part["picture"], look)]
    if scheme:
        inner.append(_answer_block(part.get("answer", ""), part.get("guide", ""), look))
    else:
        inner.append(_space(part["space"]))
    inner += [_part(sub, i, depth + 1, look, scheme=scheme) for i, sub in enumerate(part["parts"])]
    return f'<div class="part depth{depth}"><div class="plabel">({label})</div><div class="pbody">{"".join(inner)}</div></div>'


def _answer_block(answer: str, guide: str, look: Pictures) -> str:
    bits = []
    if answer.strip():
        bits.append(f'<div class="answer"><span class="tag">Answer:</span> {rich(answer, look)}</div>')
    if guide.strip():
        bits.append(f'<div class="guide"><span class="tag">Guide:</span> {rich(guide, look)}</div>')
    return "".join(bits)


def _scheme_answer(question, look: Pictures) -> str:
    kind = question["type"]
    if kind == QuestionType.CHOICE:
        index = question.get("answer")
        shown = f"{_LETTERS[index]}. {rich(question['options'][index], look)}" if index is not None else ""
        return f'<div class="answer"><span class="tag">Answer:</span> {shown}</div>'
    if kind == QuestionType.TRUE_FALSE:
        shown = {True: "True", False: "False"}.get(question.get("answer"), "")
        return f'<div class="answer"><span class="tag">Answer:</span> {shown}</div>'
    if kind == QuestionType.FILL:
        shown = "; ".join(rich(a, look) for a in question["answer"])
        return f'<div class="answer"><span class="tag">Answers:</span> {shown}</div>'
    if kind == QuestionType.MATCHING:
        shown = ", ".join(
            f"{i + 1} → {_LETTERS[pick]}" for i, pick in enumerate(question["answer"]) if pick is not None
        )
        return f'<div class="answer"><span class="tag">Answers:</span> {shown}</div>'
    return ""


def _question(question, number, look: Pictures, *, scheme: bool) -> str:
    kind = question["type"]
    answers = question["answer"] if scheme and kind == QuestionType.FILL else None
    inner = [f'<div class="qtext">{rich(question["text"], look, answers=answers)}']
    whole_marks = content.as_marks(content.question_halves(question))
    if not content.is_objective(question) and not (kind == QuestionType.THEORY and question.get("parts")):
        inner.append(_marks_note(whole_marks))
    inner.append("</div>")
    inner += [_table(question["table"], look), _picture(question["picture"], look)]
    if kind == QuestionType.CHOICE:
        inner.append(_options(question, look, answer_shown=scheme))
    elif kind == QuestionType.TRUE_FALSE and not scheme:
        inner.append('<div class="truefalse">True &nbsp;&nbsp;/&nbsp;&nbsp; False</div>')
    elif kind == QuestionType.MATCHING:
        inner.append(_matching(question, look))
    if scheme:
        inner.append(_scheme_answer(question, look))
        if kind in (QuestionType.SHORT, QuestionType.THEORY) and not question.get("parts"):
            inner.append(_answer_block(question.get("answer", ""), "", look))
        inner.append(_answer_block("", question.get("guide", ""), look))
        if kind == QuestionType.THEORY and question.get("parts"):
            inner.append(f'<div class="qtotal">Question {number}: {_marks_text(whole_marks)} in all</div>')
    elif content.may_leave_space(question) and not question.get("parts"):
        inner.append(_space(question.get("space")))
    inner += [_part(part, i, 1, look, scheme=scheme) for i, part in enumerate(question.get("parts") or [])]
    keep = " keep" if content.is_objective(question) else ""
    return f'<div class="question{keep}"><div class="qnum">{number}.</div><div class="qbody">{"".join(inner)}</div></div>'


def _answer_rule(section) -> str:
    if section["answer"]["mode"] == "any":
        count = section["answer"]["count"]
        return f"Answer any {count} question{'s' if count > 1 else ''} in this section."
    return "Answer all the questions in this section."


def _section(section, index, section_marks, look: Pictures, *, scheme: bool) -> str:
    name = escape(content.section_name(section, index))
    marks = f' <span class="smarks">[{_marks_text(section_marks)}]</span>' if section_marks is not None else ""
    parts = [f'<section class="section"><h2>{name}{marks}</h2>']
    if not scheme:
        if section["instructions"]:
            parts.append(f'<div class="sinstructions">{rich(section["instructions"], look)}</div>')
        parts.append(f'<div class="srule">{_answer_rule(section)}</div>')
    parts += [_question(q, n + 1, look, scheme=scheme) for n, q in enumerate(section["questions"])]
    parts.append("</section>")
    return "".join(parts)


def default_title(paper) -> str:
    return f"{paper.term.name} {PaperKind(paper.kind).label}"


def _header(paper, header, *, scheme: bool, total) -> str:
    logo = f'<img class="logo" alt="" src="{header.logo}">' if header.logo else ""
    lines = [f'<div class="name">{escape(header.school_name)}</div>']
    if header.motto:
        lines.append(f'<div class="motto">{escape(header.motto)}</div>')
    contact = " · ".join(v for v in (header.address, *header.contacts) if v)
    if contact:
        lines.append(f'<div class="contact">{escape(contact)}</div>')
    title = escape(paper.title or default_title(paper))
    session = escape(paper.term.session.name)
    facts = [
        ("Subject", paper.class_subject.subject.name), ("Class", paper.class_subject.academic_class.name),
        ("Time allowed", _time_allowed(paper.minutes)), ("Total marks", number(total)),
    ]
    cells = "".join(f"<td><span class='fact'>{k}:</span> <b>{escape(v)}</b></td>" for k, v in facts if v)
    banner = ('<div class="banner">Marking scheme: for teachers and examiners only. Never give it to pupils.</div>'
              if scheme else "")
    return (f'<header class="school" style="border-color:{header.main}">{logo}<div class="who">{"".join(lines)}</div>'
            f'</header><div class="title">{title}</div><div class="session">{session} session</div>'
            f'<table class="facts"><tr>{cells}</tr></table>{banner}')


def _candidate() -> str:
    return ('<table class="candidate"><tr><td class="label">Name:</td><td class="write wide"></td>'
            '<td class="label">Admission no.:</td><td class="write"></td></tr></table>')


_CSS = """
@page { size: A4; margin: 15mm 15mm 18mm 15mm;
  @bottom-center { content: "Page " counter(page) " of " counter(pages); font: %(small)spt "SkulGen Noto Sans"; }
  @bottom-right { content: "%(turn)s"; font: bold %(small)spt "SkulGen Noto Sans"; }
  %(top)s }
body { font-family: "SkulGen Noto Sans", sans-serif; font-size: %(size)spt; line-height: 1.45; color: #1A1A1A; }
header.school { display: flex; align-items: center; gap: 4mm; border-bottom: 2pt solid; padding-bottom: 2mm; }
header.school .logo { width: 20mm; height: 20mm; object-fit: contain; }
header.school .who { flex: 1; text-align: center; }
.name { font-size: 1.5em; font-weight: bold; text-transform: uppercase; }
.motto { font-style: italic; } .contact { font-size: 0.8em; }
.title { margin-top: 3mm; text-align: center; font-weight: bold; font-size: 1.2em; text-transform: uppercase; }
.session { text-align: center; font-size: 0.9em; }
table.facts { width: 100%%; margin: 2mm 0; border-collapse: collapse; } table.facts td { padding: 1mm 0; }
.fact { color: #444; }
table.candidate { width: 100%%; border-collapse: collapse; margin: 2mm 0 3mm; }
table.candidate td.label { width: 1%%; white-space: nowrap; padding-right: 2mm; }
table.candidate td.write { border-bottom: 0.6pt solid #000; } table.candidate td.wide { width: 55%%; }
.instructions { border: 0.8pt solid #000; padding: 2mm 3mm; margin-bottom: 4mm; }
.instructions .head { font-weight: bold; text-transform: uppercase; font-size: 0.85em; }
.banner { border: 1.2pt solid #000; padding: 2mm; text-align: center; font-weight: bold; margin: 2mm 0 4mm; }
section.section h2 { font-size: 1.05em; text-transform: uppercase; margin: 5mm 0 1mm; break-after: avoid; }
.smarks, .qmarks { font-weight: normal; float: right; }
.sinstructions { font-style: italic; } .srule { font-style: italic; margin-bottom: 2mm; break-after: avoid; }
.question { display: flex; margin: 2.5mm 0; } .question.keep { break-inside: avoid; }
.qnum { width: 8mm; flex: none; font-weight: bold; } .qbody { flex: 1; min-width: 0; }
.part { display: flex; margin: 1.5mm 0; break-inside: avoid-page; } .plabel { width: 9mm; flex: none; }
.pbody { flex: 1; min-width: 0; }
table.options { width: 100%%; border-collapse: collapse; margin-top: 1mm; table-layout: fixed; }
table.options td { vertical-align: top; padding: 0.5mm 2mm 0.5mm 0; }
.letter { font-weight: bold; } td.option.right { font-weight: bold; text-decoration: underline; }
.truefalse { margin-top: 1mm; font-weight: bold; }
table.qtable { border-collapse: collapse; margin: 1.5mm 0; }
table.qtable th, table.qtable td { border: 0.6pt solid #000; padding: 1mm 2.5mm; text-align: center; }
table.qtable th { background: #EEEEEE; }
table.matching { border-collapse: collapse; margin: 1.5mm 0; width: 100%%; }
table.matching th { text-align: left; } table.matching td { padding: 0.5mm 1.5mm; vertical-align: top; }
table.matching td.num { width: 6mm; font-weight: bold; } table.matching .gap { width: 8mm; }
.picture { margin: 2mm 0; } .picture img { display: block; } .picture.missing { font-style: italic; color: #666; }
.blank { display: inline-block; min-width: 30mm; border-bottom: 0.6pt solid #000; height: 1em; }
.blank.filled { height: auto; font-weight: bold; padding: 0 1mm; min-width: 10mm; }
.lines { margin-top: 1mm; } .line { height: %(line)smm; border-bottom: 0.4pt solid #777; }
.graph { margin-top: 2mm; border: 0.8pt solid #000;
  background-image: linear-gradient(to right, #8A8A8A 0.4pt, transparent 0.4pt),
    linear-gradient(to bottom, #8A8A8A 0.4pt, transparent 0.4pt),
    linear-gradient(to right, #D0D0D0 0.25pt, transparent 0.25pt),
    linear-gradient(to bottom, #D0D0D0 0.25pt, transparent 0.25pt);
  background-size: 10mm 10mm, 10mm 10mm, 2mm 2mm, 2mm 2mm; }
img.maths { display: inline-block; }
code { font-family: monospace; }
.answer, .guide { margin-top: 1mm; padding: 1mm 2mm; border-left: 2pt solid #000; }
.guide { border-left-color: #888; } .tag { font-weight: bold; } .qtotal { font-style: italic; margin-top: 1mm; }
.end { text-align: center; font-weight: bold; margin-top: 8mm; text-transform: uppercase; }
.watermark { position: fixed; top: 110mm; left: -10mm; width: 200mm; text-align: center; transform: rotate(-35deg);
  font-size: 44pt; font-weight: bold; color: rgba(200, 0, 0, 0.14); }
"""


def build(paper, document, header, look: Pictures, *, scheme: bool, draft: bool, last_page: int | None = None) -> str:
    """The whole document. `last_page`, once known, takes "Turn over" off that page."""
    totals = content.marks(document)
    small = round(look.size_pt * 0.75, 1)
    top = ('@top-right { content: "Marking scheme: not for pupils"; font: bold %spt "SkulGen Noto Sans"; }' % small
           if scheme else "")
    css = _CSS % {"size": look.size_pt, "small": small, "turn": "" if scheme else "Turn over", "top": top,
                  "line": 10 if look.size_pt > 12 else 8.5}
    if last_page:
        css += '@page :nth(%d) { @bottom-right { content: none; } }' % last_page
    body = [_header(paper, header, scheme=scheme, total=totals["total"])]
    if not scheme:
        body.append(_candidate())
        if paper.instructions:
            body.append(f'<div class="instructions"><div class="head">Instructions</div>{rich(paper.instructions, look)}</div>')
    body += [
        _section(section, index, totals["sections"][index], look, scheme=scheme)
        for index, section in enumerate(document["sections"])
    ]
    body.append(f'<div class="end">{"End of marking scheme" if scheme else "End of paper"}</div>')
    watermark = '<div class="watermark">DRAFT: NOT APPROVED</div>' if draft else ""
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{css}</style></head>'
            f"<body>{watermark}{''.join(body)}</body></html>")
