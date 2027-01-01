"""Labels for the packs of answer booklets a SkulGen Print order is delivered in (print.md 5): each pack's label says
the school, the order, what is in it and its booklet numbers, with spaces for the school to write how many were used,
spoiled and returned. Ten labels to an A4 page, to cut out and stick on.
"""

from html import escape

from .look import Look

LABELS_PER_PAGE = 10


def _e(value) -> str:
    return escape(str(value or ""), quote=True)


def _label(look: Look, pack: dict) -> str:
    lines = "".join(f'<div class="line">{_e(line)}</div>' for line in pack.get("lines") or ())
    return (
        '<td><div class="label">'
        f'<div class="school">{_e(look.school_name)}</div>'
        f'<div class="title">{_e(pack["title"])}</div>{lines}'
        f'<div class="range">Booklet No. <b>{_e(pack["first"])}</b> to <b>{_e(pack["last"])}</b></div>'
        f'<div class="count">{int(pack["count"])} booklets</div>'
        '<table class="record"><tr><td>Used</td><td>Spoiled</td><td>Returned</td></tr>'
        '<tr><td></td><td></td><td></td></tr></table>'
        "</div></td>"
    )


def build(look: Look, packs: list[dict]) -> str:
    pages = []
    for start in range(0, max(len(packs), 1), LABELS_PER_PAGE):
        chunk = packs[start:start + LABELS_PER_PAGE]
        rows = ["<tr>" + "".join(_label(look, p) for p in chunk[i:i + 2]) + "</tr>" for i in range(0, len(chunk), 2)]
        pages.append(f'<div class="page"><table class="labels">{"".join(rows)}</table></div>')
    main = look.main
    css = f"""
  @page {{ size: A4; margin: 12mm; }}
  html {{ font-family: "SkulGen Noto Sans"; font-size: 9pt; color: #1A1A1A; line-height: 1.3; }}
  body {{ margin: 0; }}
  * {{ overflow-wrap: anywhere; box-sizing: border-box; }}
  .page {{ width: 186mm; height: 272mm; overflow: hidden; page-break-after: always; }}
  .page:last-child {{ page-break-after: auto; }}
  table.labels {{ border-collapse: separate; border-spacing: 0 0; width: 100%; table-layout: fixed; }}
  table.labels > tbody > tr > td, table.labels > tr > td {{ width: 50%; height: 54mm; padding: 1.5mm; vertical-align: top; }}
  .label {{ height: 51mm; border: .8pt dashed #777; border-radius: 2mm; padding: 3mm 4mm; overflow: hidden; }}
  .school {{ font-size: 11pt; font-weight: 700; color: {main}; line-height: 1.15; }}
  .title {{ font-weight: 700; margin-top: 1mm; }}
  .line {{ font-size: 8.5pt; color: #333; white-space: nowrap; overflow: hidden; }}
  .range {{ margin-top: 2mm; font-size: 10pt; }}
  .range b {{ font-size: 12pt; letter-spacing: .5pt; }}
  .count {{ font-size: 8.5pt; color: #333; }}
  table.record {{ border-collapse: collapse; width: 100%; margin-top: 2mm; table-layout: fixed; }}
  table.record td {{ border: .5pt solid #777; font-size: 7.5pt; color: #555; padding: .5mm 1mm; height: 4mm; }}
  table.record tr + tr td {{ height: 7mm; }}
"""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pack labels</title>'
        f"<style>{css}</style></head><body>{''.join(pages)}</body></html>"
    )
