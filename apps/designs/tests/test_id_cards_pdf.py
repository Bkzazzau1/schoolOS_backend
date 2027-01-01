"""Student ID cards drawn for real by WeasyPrint. Skipped where WeasyPrint cannot run (a Windows machine without Pango).

Every side of a card must come out on its own page or in its own place whatever is written on it, in SkulGen's own
font, and cards of two designs must come out in one file, each page its own size."""

import io
import unittest

from django.test import SimpleTestCase

from apps.designs import format as design_format, id_card_html, pdf, pictures
from apps.designs.look import Look

needs_weasyprint = unittest.skipUnless(pdf.available(), "WeasyPrint cannot run on this machine (no Pango).")

LOOK = Look(
    school_name="Ɓauchi Ƙauna International Model Schools, Kaduna North Campus", motto="Knowledge and Service " * 4,
    address="4 Ahmadu Bello Way, Kaduna", contacts=("0803 000 0000", "office@example.ng"), main="#2140AC",
    accent="#A8F0C8", logo=None, watermark_logo=None, signatures=(), fingerprint="f",
)
CARD = id_card_html.Card(
    name="Ƙasimu Ọlásùnkànmí Ɓello-Ɗanjuma Adébáyọ̀", class_name="JSS 2 Gold", admission_number="SKG/2026/0001",
    student_code="SEC-2026-0001", valid_until="31 July 2027",
    qr=pictures.qr_data_uri("https://api.skulgen.com/verify/abcdefghijklmnopqrstuvwxyzABCDEF/"),
)
LONG = id_card_html.Card(**{**CARD.__dict__, "name": "Ọlásùnkànmí " * 12, "class_name": "Junior Secondary " * 6})
MM = 72 / 25.4


def _design(**settings):
    return design_format.normalize({"format": 1, "product": "id_card", "template": "classic",
                                    "settings": {"expiresOn": "2027-07-31", **settings}})


def _read(data):
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(data))


def _sizes(reader):
    return [(round(float(page.mediabox.width) / MM, 1), round(float(page.mediabox.height) / MM, 1))
            for page in reader.pages]


@needs_weasyprint
class RealIdCardTests(SimpleTestCase):
    def test_a_sheet_has_a_page_of_fronts_and_a_page_of_backs_for_every_ten_cards(self):
        reader = _read(pdf.html_to_pdf(id_card_html.build(_design(), LOOK, [CARD, LONG] * 6, layout="sheet")))
        self.assertEqual(_sizes(reader), [(210.0, 297.0)] * 4)
        text = reader.pages[0].extract_text()
        self.assertIn("Ɓello-Ɗanjuma", text)
        self.assertIn("SKG/2026/0001", text)
        self.assertIn("Scan to check this card", reader.pages[1].extract_text())

    def test_a_card_printer_gets_each_side_on_its_own_page_with_bleed_however_long_the_name(self):
        for design in (_design(), _design(orientation="portrait"), _design(back={"show": False})):
            reader = _read(pdf.html_to_pdf(id_card_html.build(design, LOOK, [LONG, CARD], layout="single")))
            wide = design["settings"]["orientation"] == "landscape"
            size = (91.6, 60.0) if wide else (60.0, 91.6)
            sides = 2 if design["settings"]["back"]["show"] else 1
            self.assertEqual(_sizes(reader), [size] * (2 * sides), design["settings"])

    def test_cards_of_two_designs_come_out_in_one_file(self):
        htmls = [
            id_card_html.build(_design(), LOOK, [CARD] * 3, layout="sheet"),
            id_card_html.build(_design(orientation="portrait"), LOOK, [CARD] * 2, layout="single"),
        ]
        reader = _read(pdf.htmls_to_pdf(htmls))
        self.assertEqual(_sizes(reader), [(210.0, 297.0)] * 2 + [(60.0, 91.6)] * 4)
        self.assertIn("Ɓello-Ɗanjuma", reader.pages[4].extract_text())

    def test_the_preview_shows_the_front_and_the_back_side_by_side(self):
        reader = _read(pdf.html_to_pdf(id_card_html.build(_design(), LOOK, [CARD], layout="preview")))
        self.assertEqual(len(reader.pages), 1)
        text = reader.pages[0].extract_text()
        self.assertIn("Front", text)
        self.assertIn("Back", text)
        self.assertIn("SAMPLE", text)
