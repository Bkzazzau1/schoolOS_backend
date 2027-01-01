"""Real files, drawn by WeasyPrint and joined by pypdf. Skipped where WeasyPrint cannot run (Windows without Pango);
they run on Linux, where the server makes its files."""

import hashlib
import io
import unittest

from apps.designs import pdf
from apps.designs.models import IssuedDocument
from apps.media.storage import get_storage
from apps.printing.models import PrintOrder

from .base import PrintTestCase

needs_weasyprint = unittest.skipUnless(pdf.available(), "WeasyPrint cannot run on this machine (no Pango).")


def drawn(page) -> dict:
    """What a page draws: its drawing instructions, and each font's program, letter map and widths."""
    out = {"content": hashlib.sha256(page.get_contents().get_data()).hexdigest()}
    for key, ref in page["/Resources"]["/Font"].items():
        font = ref.get_object()
        parts = [font] + [d.get_object() for d in (font.get("/DescendantFonts") or ())]
        found = []
        for part in parts:
            if "/ToUnicode" in part:
                found.append(hashlib.sha256(part["/ToUnicode"].get_object().get_data()).hexdigest())
            if "/W" in part:
                found.append(str(part["/W"]))
            if "/FontDescriptor" in part:
                descriptor = part["/FontDescriptor"].get_object()
                for file_key in ("/FontFile2", "/FontFile3", "/FontFile"):
                    if file_key in descriptor:
                        found.append(hashlib.sha256(descriptor[file_key].get_object().get_data()).hexdigest())
        out[str(key)] = found
    return out


@needs_weasyprint
class RealFileTests(PrintTestCase):
    fake_pdfs = False

    def test_a_class_file_draws_each_pupils_frozen_card_exactly(self):
        from pypdf import PdfReader

        self.pupil(self.primary, "Ɓilkisu", "Ɗanƙwambo")
        self.pupil(self.primary, "Adéṣọlá", "Ọlọ́rọ̀")
        order = self.order()
        made = self.made(order)
        self.assertEqual(made["files"]["status"], "ready", made["files"]["error"])
        (only,) = made["files"]["items"]
        joined = PdfReader(io.BytesIO(self.file_bytes(order, only)))
        self.assertEqual(joined.metadata.title, "PR-00001 Primary 5A")

        pages = []
        for item in PrintOrder.objects.get(id=order["id"]).items.order_by("position"):
            copy = IssuedDocument.objects.select_related("pdf").get(id=item.issued_document_id)
            card = PdfReader(io.BytesIO(get_storage().read_bytes(copy.pdf.storage_key, max_bytes=25 * 1024 * 1024)))
            # Not the PDF's text layer: WeasyPrint writes a wrong one for a page with "ṣ" (the letters are drawn
            # right; apps/designs/tests/test_pdf.py checks the drawing). The copy and the file are compared instead.
            pages.extend(card.pages)
        self.assertEqual(len(joined.pages), len(pages))
        self.assertEqual(only["pages"], len(pages))
        for printed, frozen in zip(joined.pages, pages):
            self.assertEqual(drawn(printed), drawn(frozen))


@needs_weasyprint
class RealSheetFileTests(PrintTestCase):
    """An exam sheet order's real files: named booklets one set a subject, numbered, with their pack labels."""

    fake_pdfs = False

    def test_named_booklets_and_their_labels_are_real_files(self):
        from pypdf import PdfReader

        self.add_subject(self.primary, "English")
        for first, surname in (("Ɓilkisu", "Ɗanƙwambo"), ("Adéṣọlá", "Ọlọ́rọ̀")):
            self.pupil(self.primary, first, surname, card=False)
        self._requests += 1
        response = self.post("orders/", {"requestId": "sheets-real", "product": "answer_booklet", "sheetKind": "named",
                                         "termId": str(self.term.id), "classIds": [str(self.primary.id)],
                                         "perSubject": True})
        self.assertEqual(response.status_code, 201, response.content)
        order = response.json()
        made = self.made(order)
        self.assertEqual(made["files"]["status"], "ready", made["files"]["error"])
        booklets, labels = made["files"]["items"]
        data = PdfReader(io.BytesIO(self.file_bytes(order, booklets)))
        self.assertEqual((len(data.pages), booklets["pages"], booklets["copies"]), (32, 32, 4))
        self.assertEqual(data.metadata.title, f"{made['reference']} Primary 5A")
        self.assertEqual(len(PdfReader(io.BytesIO(self.file_bytes(order, labels))).pages), 1)
        self.assertEqual((booklets["firstNumber"], booklets["lastNumber"]), ("000001", "000004"))
