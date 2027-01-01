"""Making an order's files: the frozen copy of each pupil's released card (issued through designs), one class to a
file in the class's roster order, split into parts only when a file would be too large.

The copies are the same frozen PDFs the QR codes check (apps/designs IssuedDocument): the files join them page for
page and add nothing (only each font subset is named after what it holds; see _name_subsets_by_contents). A class whose files are already made in this round is not made again when the work is retried.
If a card can no longer be printed (it was reopened for correction, say), the order goes back to draft with the
reason, for the school to check it again.
"""

import hashlib
import io
from collections.abc import Callable

from django.db import transaction

from apps.media.generated import store_generated

from . import checks, sources, states
from .constants import FILE_PART_MAX_BYTES, MEDIA_CATEGORY, MEDIA_OWNER, FilesStatus, ProductKind, State
from .models import PrintFile, PrintFileJob, PrintOrder


def join(pdfs: list[bytes], title: str) -> tuple[bytes, int]:
    """One PDF of these, page for page. Returns it and its page count."""
    from pypdf import PdfReader, PdfWriter  # only the print worker needs it

    writer = PdfWriter()
    # Every card stays open until the file is written: pypdf knows what it has copied from each card by the card's
    # place in memory, and a card closed early lets the next take its place, so its pages would be drawn with the
    # earlier card's letters.
    readers = [PdfReader(io.BytesIO(data)) for data in pdfs]
    for reader in readers:
        for page in reader.pages:
            _name_subsets_by_contents(page.get("/Resources"), set())
            writer.add_page(page)
    # The school's logo, and font subsets that really are the same, are kept once rather than once a card.
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    writer.add_metadata({"/Title": title, "/Producer": "SkulGen Print"})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), len(writer.pages)


def _name_subsets_by_contents(resources, seen: set) -> None:
    """WeasyPrint names a font subset after the font alone ("NFVCPM+SkulGen-Noto-Sans"), so every card's subset has
    the same name although each holds only the letters on that card. In one file, a viewer or a printer's software
    may then draw one card's text with another card's letters. Each subset is renamed after what it holds, so
    different subsets have different names and the same subset keeps one."""
    if resources is None:
        return
    resources = resources.get_object()
    if id(resources) in seen:
        return
    seen.add(id(resources))
    fonts = resources.get("/Font")
    for ref in (fonts.get_object().values() if fonts is not None else ()):
        _rename_subset(ref.get_object())
    forms = resources.get("/XObject")
    for ref in (forms.get_object().values() if forms is not None else ()):
        form = ref.get_object()
        if form.get("/Subtype") == "/Form":
            _name_subsets_by_contents(form.get("/Resources"), seen)


def _rename_subset(font) -> None:
    from pypdf.generic import NameObject

    name = str(font.get("/BaseFont", ""))
    if "+" not in name:
        return
    parts = [font] + [d.get_object() for d in (font.get("/DescendantFonts") or ())]
    digest = hashlib.sha256(name.encode())
    descriptors = [p["/FontDescriptor"].get_object() for p in parts if "/FontDescriptor" in p]
    for descriptor in descriptors:
        for key in ("/FontFile2", "/FontFile3", "/FontFile"):
            if key in descriptor:
                digest.update(descriptor[key].get_object().get_data())
    for part in parts:
        if "/ToUnicode" in part:
            digest.update(part["/ToUnicode"].get_object().get_data())
    tag = "".join(chr(ord("A") + b % 26) for b in digest.digest()[:6])
    renamed = NameObject(f"/{tag}+{name.split('+', 1)[1]}")
    for part in parts:
        if "/BaseFont" in part:
            part[NameObject("/BaseFont")] = renamed
    for descriptor in descriptors:
        descriptor[NameObject("/FontName")] = renamed


def parts(copies: list[bytes], limit: int | None = None) -> list[list[int]]:
    """The cards (by index) in each part: as many in a part as stay under the limit, at least one."""
    limit = limit or FILE_PART_MAX_BYTES
    out, current, size = [], [], 0
    for index, data in enumerate(copies):
        if current and size + len(data) > limit:
            out.append(current)
            current, size = [], 0
        current.append(index)
        size += len(data)
    if current:
        out.append(current)
    return out


def _stale(order: PrintOrder, job: PrintFileJob) -> bool:
    return (order.state != State.AWAITING_APPROVAL or order.files_round != job.round
            or order.files_status != FilesStatus.MAKING)


def _give_back(job: PrintFileJob, reason: str, *, failed: bool = False) -> None:
    """The order goes back to draft, saying why, so the school can check it and send it again."""
    with transaction.atomic():
        order = PrintOrder.objects.select_for_update().get(id=job.order_id)
        if _stale(order, job):
            return
        order.files_status = FilesStatus.FAILED if failed else FilesStatus.NONE
        order.files_error = reason[:300]
        order.save(update_fields=["files_status", "files_error", "updated_at"])
        states.move(order, State.DRAFT, by=states.SERVER, action="files_failed" if failed else "returned", reason=reason)


def give_up(job: PrintFileJob) -> None:
    """The work failed every time it was tried."""
    _give_back(job, "The files could not be made. Send the order for approval again, or ask SkulGen.", failed=True)


def make(job: PrintFileJob, *, keep_alive: Callable[[], None] = lambda: None) -> None:
    order = PrintOrder.objects.select_related("school", "product", "submitted_by__school", "submitted_by__user") \
        .get(id=job.order_id)
    if _stale(order, job):
        return
    if order.sheet_kind:
        from . import sheet_files  # here, not at the top: sheet_files joins its files with this module

        sheet_files.make(order, job, keep_alive=keep_alive)
        return
    if order.product.kind == ProductKind.ID_CARD:
        from . import id_card_orders  # likewise

        id_card_orders.make(order, job, keep_alive=keep_alive)
        return
    membership = order.submitted_by
    items = list(checks.printed(order).order_by("position"))
    done = set(PrintFile.objects.filter(order=order, round=job.round).values_list("class_id", flat=True))
    for chosen in order.classes:
        class_items = [item for item in items if item.class_id == chosen["id"]]
        if not class_items or chosen["id"] in done:
            continue
        copies, gone = [], []
        for item in class_items:
            copy = sources.issue(membership, item.card_id) if item.card_id else None
            if copy is None:
                gone.append(item.student_name)
            copies.append(copy)
            keep_alive()
        if gone:
            _give_back(job, f"{len(gone)} report card(s) can no longer be printed ({', '.join(gone[:3])}). "
                            "Check the order again.")
            return
        _store_class(order, job, chosen, class_items, copies)
    finish(order, job)


def finish(order: PrintOrder, job: PrintFileJob) -> None:
    """Every file of the round is made: the order's files are ready to check."""
    with transaction.atomic():
        locked = PrintOrder.objects.select_for_update().get(id=order.id)
        if _stale(locked, job):
            return
        made = PrintFile.objects.filter(order=locked, round=job.round)
        locked.files_status, locked.files_error = FilesStatus.READY, ""
        locked.save(update_fields=["files_status", "files_error", "updated_at"])
        states.record(locked, "files_ready", detail={
            "round": job.round, "files": made.count(), "pages": sum(made.values_list("pages", flat=True)),
        })


def _store_class(order, job, chosen, class_items, copies) -> None:
    groups = parts([copy.pdf for copy in copies])
    joined = []
    for number, indexes in enumerate(groups, start=1):
        title = f"{order.reference} {chosen['name']}" + (f" part {number} of {len(groups)}" if len(groups) > 1 else "")
        data, pages = join([copies[i].pdf for i in indexes], title)
        joined.append((number, indexes, title, data, pages))
    with transaction.atomic():
        locked = PrintOrder.objects.select_for_update().get(id=order.id)
        if _stale(locked, job):
            return
        for number, indexes, title, data, pages in joined:
            asset = store_generated(
                locked.school, owner_type=MEDIA_OWNER, owner_id=str(locked.id), category=MEDIA_CATEGORY,
                file_name=f"{title}.pdf", data=data, mime_type="application/pdf", made_for=locked.submitted_by,
            )
            PrintFile.objects.create(
                order=locked, round=job.round, class_id=chosen["id"], class_name=chosen["name"], part=number,
                parts=len(groups), copies=len(indexes), pages=pages, asset=asset, sha256=asset.checksum_sha256,
                byte_size=asset.byte_size,
            )
        for item, copy in zip(class_items, copies):
            item.issued_document_id, item.card_version = copy.id, copy.card_version
            item.save(update_fields=["issued_document_id", "card_version"])
