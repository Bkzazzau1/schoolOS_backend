"""Exam sheets drawn for real by WeasyPrint. Skipped where WeasyPrint cannot run (a Windows machine without Pango).

Each sheet must come out with exactly its pages, every letter of a Nigerian name in SkulGen's own font, and an
objective sheet's answer boxes stamped on every pupil's page."""

import io
import unittest

from django.test import SimpleTestCase

from apps.designs import format as design_format, pdf, sheet_html, sheets
from apps.designs.look import Look

needs_weasyprint = unittest.skipUnless(pdf.available(), "WeasyPrint cannot run on this machine (no Pango).")

LOOK = Look(
    school_name="Ɓauchi Ƙauna International Model Schools", motto="Knowledge and Service", address="Kaduna",
    contacts=("0803",), main="#2140AC", accent="#A8F0C8", logo=None, watermark_logo=None, signatures=(),
    fingerprint="f",
)
PUPIL = sheet_html.Pupil("Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀", "SKG/2026/0001", "JSS 2 Gold")
FILL = sheet_html.Fill(term="First Term 2026/2027", subject="Mathematics", class_name="JSS 2 Gold")


def _sheet(product, **settings):
    return design_format.normalize({"format": 1, "product": product, "template": "classic", "settings": settings})


def _read(data):
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(data))


@needs_weasyprint
class RealSheetTests(SimpleTestCase):
    def test_every_sheet_has_exactly_its_pages_whatever_is_written_on_it(self):
        long_words = "Write clearly. " * 40
        for design, expected in (
            (_sheet("answer_booklet", pages=12, instructions=long_words[:600], marksTable=20), 12),
            (_sheet("answer_sheet", marksTable=10), 2),
            (_sheet("graph_sheet", grid="1mm"), 1),
            (_sheet("objective_sheet", questions=200, options="ABCDE"), 2),
        ):
            with self.subTest(product=design["product"]):
                data = sheets.draw(design, LOOK, [sheet_html.Copy(PUPIL, "000123"), sheet_html.Copy(PUPIL)], FILL)
                self.assertEqual(len(_read(data).pages), expected * 2)

    def test_names_print_whole_in_skulgens_font(self):
        data = sheets.draw(_sheet("answer_booklet", pages=4), LOOK, [sheet_html.Copy(PUPIL, "000123")], FILL)
        text = _read(data).pages[0].extract_text()
        for letter in ("Ƙ", "Ɓ", "Ɗ", "Ọ"):
            self.assertIn(letter, text)
        self.assertIn("000123", text)
        fonts = {str(font) for page in _read(data).pages for font in _fonts(page)}
        self.assertTrue(fonts and all("SkulGen" in font or "Noto" in font for font in fonts), fonts)

    def test_objective_answer_boxes_are_on_every_pupils_page(self):
        copies = [sheet_html.Copy(sheet_html.Pupil(f"Pupil {n}", f"ADM-{n}", "JSS 1A")) for n in range(3)]
        data = sheets.draw(_sheet("objective_sheet", questions=60), LOOK, copies, FILL)
        reader = _read(data)
        self.assertEqual(len(reader.pages), 3)
        for n, page in enumerate(reader.pages):
            text = page.extract_text()
            self.assertIn(f"ADM-{n}", text)
            self.assertIn("60", text)


def _fonts(page):
    resources = page["/Resources"]
    found = [font.get_object()["/BaseFont"] for font in (resources.get("/Font") or {}).values()]
    for xobject in (resources.get("/XObject") or {}).values():
        inner = xobject.get_object().get("/Resources") or {}
        found += [font.get_object()["/BaseFont"] for font in (inner.get("/Font") or {}).values()]
    return found
