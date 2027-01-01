"""Making an exam sheet order's files (print.md 5, step 10), in the background like a report card order's (jobs.py).

- A named order: one file for each class, its pupils in class-list order (subject by subject, when it is one set a
  subject), each sheet with the pupil's name, admission number and class.
- A blank order of booklets: every booklet is still its own, with its own number, so the file holds them all.
- A blank order of sheets: one copy, which the printer prints as many times as were ordered (`runs`).

Booklets are numbered in the files' order from the school's own run (shared with its downloads, so no two booklets
share a number), and the order keeps its numbers if its files are made again with as many booklets. A labels file
gives each pack of booklets its label, saying its numbers, so the school can record what was used, spoiled and
returned.

Sheets are drawn a few hundred pages at a time and each file made from its own batches, so a large order never needs
much memory; a file is split into parts of at most PART_PAGES pages. A file already made in this round is not made
again when the work is retried.
"""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field

from django.db import transaction

from apps.media.generated import store_generated

from . import checks, files, sheet_orders, sources
from .constants import BOOKLET, BOOKLET_PACK, MEDIA_CATEGORY, MEDIA_OWNER, SHEET_DRAW_PAGES, SHEET_EXTRA, SHEET_NAMED
from .models import PrintFile, PrintFileJob, PrintOrder

#: At most this many pages in one file: a part of a large class, or of a large blank order.
PART_PAGES = 2000
BLANK, LABELS = "blank", "labels"


@dataclass
class Group:
    #: The class's id ("blank" for a blank order): what the files of it are filed under.
    key: str
    name: str
    section: str
    copies: list[sources.SheetCopy] = field(default_factory=list)
    #: How many times the printer prints each file of it.
    runs: int = 1


def groups(order: PrintOrder) -> list[Group]:
    """What goes in the files, in order."""
    code = order.product.code
    if order.sheet_kind != SHEET_NAMED:
        count = order.quantity if code == BOOKLET else 1
        return [Group(BLANK, sheet_orders.blank_name(order), order.sheet_section,
                      [sources.SheetCopy(subject=order.sheet_subject)] * count,
                      runs=1 if code == BOOKLET else order.quantity)]
    items = list(checks.printed(order).order_by("position"))
    out = []
    for chosen in order.classes:
        pupils = [item for item in items if item.class_id == chosen["id"]]
        if not pupils:
            continue
        subjects = (chosen.get("subjects") or []) if order.sheet_per_subject else [order.sheet_subject]
        copies = [
            sources.SheetCopy(name=item.student_name, admission_number=item.admission_number,
                              class_name=item.class_name, subject=subject)
            for subject in subjects for item in pupils for _ in range(order.sheet_copies)
        ]
        out.append(Group(chosen["id"], chosen["name"], chosen.get("section", ""), copies))
    return out


def _numbered(order: PrintOrder, job: PrintFileJob, found: list[Group]) -> bool:
    """Give the booklets their numbers, in the files' order. False when the work is no longer wanted."""
    total = sum(len(group.copies) for group in found)
    with transaction.atomic():
        locked = PrintOrder.objects.select_for_update().get(id=order.id)
        if files._stale(locked, job):
            return False
        kept = locked.serial_first is not None and locked.serial_last - locked.serial_first + 1 == total
        if not kept:
            first = sources.allocate_serials(locked.school, total, membership=locked.submitted_by,
                                             reference=locked.reference, term_id=locked.term_id)
            locked.serial_first, locked.serial_last = first, first + total - 1
            locked.save(update_fields=["serial_first", "serial_last", "updated_at"])
        number = locked.serial_first
    for group in found:
        group.copies = [dataclasses.replace(copy, serial=sources.serial_text(number + index))
                        for index, copy in enumerate(group.copies)]
        number += len(group.copies)
    order.serial_first, order.serial_last = number - total, number - 1
    return True


def packs(order: PrintOrder, found: list[Group]) -> list[dict]:
    """The packs the booklets go in: at most BOOKLET_PACK each, never two classes or two subjects in one."""
    out = []
    for group in found:
        runs: list[list[sources.SheetCopy]] = []
        for copy in group.copies:
            if runs and runs[-1][0].subject == copy.subject:
                runs[-1].append(copy)
            else:
                runs.append([copy])
        for run in runs:
            for start in range(0, len(run), BOOKLET_PACK):
                pack = run[start:start + BOOKLET_PACK]
                lines = [text for text in ((group.name if group.key != BLANK else ""), pack[0].subject) if text]
                out.append({"title": f"{order.reference} · {order.product.name}", "lines": lines,
                            "first": pack[0].serial, "last": pack[-1].serial, "count": len(pack)})
    return out


def _title(order: PrintOrder, name: str, number: int, parts: int) -> str:
    return f"{order.reference} {name}" + (f" part {number} of {parts}" if parts > 1 else "")


def make(order: PrintOrder, job: PrintFileJob, *, keep_alive: Callable[[], None] = lambda: None) -> None:
    code = order.product.code
    found = groups(order)
    if code == BOOKLET and not _numbered(order, job, found):
        return
    term = f"{order.term_name} {order.session_name}".strip()
    done = set(PrintFile.objects.filter(order=order, round=job.round).values_list("class_id", "part"))
    for group in found:
        per_copy = max(1, sources.sheet_pages(order.school, code, group.section))
        per_part = max(1, PART_PAGES // per_copy)
        parts = -(-len(group.copies) // per_part)
        for number in range(1, parts + 1):
            if (group.key, number) in done:
                continue
            copies = group.copies[(number - 1) * per_part:number * per_part]
            step = max(1, SHEET_DRAW_PAGES // per_copy)
            batches = []
            for start in range(0, len(copies), step):
                batches.append(sources.draw_sheets(order.school, code, group.section, copies[start:start + step],
                                                   term=term, extra=order.sheet_kind == SHEET_EXTRA))
                keep_alive()
            data, pages = files.join(batches, _title(order, group.name, number, parts))
            if not _store(order, job, group, number, parts, data, pages, count=len(copies),
                          first=copies[0].serial, last=copies[-1].serial):
                return
    if code == BOOKLET and (LABELS, 1) not in done:
        labels = packs(order, found)
        data, pages = files.join([sources.pack_labels(order.school, labels)], _title(order, "Pack labels", 1, 1))
        keep_alive()
        if not _store(order, job, Group(LABELS, "Pack labels", ""), 1, 1, data, pages, count=len(labels),
                      contents=LABELS):
            return
    files.finish(order, job)


def _store(order, job, group: Group, number: int, parts: int, data: bytes, pages: int, *, count: int,
           first: str = "", last: str = "", contents: str = "print") -> bool:
    """Keep one file of the round. False when the work is no longer wanted."""
    title = _title(order, group.name, number, parts)
    with transaction.atomic():
        locked = PrintOrder.objects.select_for_update().get(id=order.id)
        if files._stale(locked, job):
            return False
        asset = store_generated(
            locked.school, owner_type=MEDIA_OWNER, owner_id=str(locked.id), category=MEDIA_CATEGORY,
            file_name=f"{title}.pdf", data=data, mime_type="application/pdf", made_for=locked.submitted_by,
        )
        PrintFile.objects.create(
            order=locked, round=job.round, class_id=group.key, class_name=group.name, part=number, parts=parts,
            copies=count, pages=pages, runs=group.runs, first_serial=first, last_serial=last, contents=contents,
            asset=asset, sha256=asset.checksum_sha256, byte_size=asset.byte_size,
        )
    return True
