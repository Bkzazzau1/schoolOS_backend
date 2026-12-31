"""Real PDFs, drawn by WeasyPrint. Skipped where WeasyPrint cannot run (a Windows machine without Pango); they run on
Linux, where the server makes its PDFs.

A long name, twenty subjects and long comments must print whole: every subject on a page, nothing past the margins,
and every letter of Nigerian names in SkulGen's own font.
"""

import contextlib
import dataclasses
import io
import re
import unittest
import zlib

from django.test import SimpleTestCase
from PIL import Image

from apps.designs import format as design_format, pdf, pictures, report_card_html, sample
from apps.designs.look import Look, Signature

needs_weasyprint = unittest.skipUnless(pdf.available(), "WeasyPrint cannot run on this machine (no Pango).")


def _png(width, height):
    buffer = io.BytesIO()
    Image.new("RGBA", (width, height), (10, 60, 120, 255)).save(buffer, format="PNG")
    return buffer.getvalue()


def _look(**changes):
    values = {
        "school_name": "Ɓauchi Ƙauna International Model Schools, Kaduna", "motto": "Knowledge, Discipline and Service",
        "address": "4 Ahmadu Bello Way\nKaduna", "contacts": ("+234 803 000 0000", "office@school.ng"),
        "main": "#2140AC", "accent": "#A8F0C8",
        "logo": pictures.data_uri(_png(600, 600), max_side=300), "watermark_logo": None,
        "signatures": (Signature("Principal", "signature", pictures.data_uri(_png(400, 120), max_side=530)),),
        "fingerprint": "f",
    }
    values.update(changes)
    return Look(**values)


#: Every letter of Hausa and Yoruba names that a plain font lacks, in capitals and small letters, with tone marks.
LETTERS = "ɓɗƙẹọṣịƁƊƘẸỌṢỊ"
NAME = "Ɓọ́lá Ṣẹ̀gun Ịfẹ́olúwa Ɗanƙwambo-Ƙẹ́hìndé Haɓiba Ɗaɗa Ọ̀ṣọ́ Ọbịlọ̀ Ẹ̀bùn"


def _html(template="classic", card=None, **settings):
    document = design_format.normalize({"format": 1, "product": "report_card", "template": template, "settings": settings})
    card = card or sample.report_card()
    return report_card_html.build(document, _look(), card, qr=pictures.qr_data_uri("https://api.skulgen.com/verify/x/"))


def _words(rendered) -> str:
    return " ".join(" ".join(box.text for _n, box, _l, _r in _texts(rendered)).split())


def _texts(rendered):
    from weasyprint.formatting_structure import boxes

    for number, page in enumerate(rendered.pages):
        root = page._page_box
        left, right = root.content_box_x(), root.content_box_x() + root.width
        for box in root.descendants():
            if isinstance(box, boxes.TextBox):
                yield number, box, left, right


@needs_weasyprint
class RealPdfTests(SimpleTestCase):
    def test_it_is_a_pdf_with_only_skulgens_own_font(self):
        # A letter Noto Sans lacked would be drawn from another font on the server, and that font would be embedded.
        data = pdf.html_to_pdf(_html(card=dataclasses.replace(sample.report_card(), student_name=NAME)))
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertLess(len(data), 400_000)
        # The font names sit inside compressed object streams, so every stream is opened to read them.
        parts = [data]
        for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
            with contextlib.suppress(zlib.error):
                parts.append(zlib.decompress(stream))
        fonts = set(re.findall(rb"/BaseFont\s*/(?:[A-Z]{6}\+)?([A-Za-z0-9-]+)", b"\n".join(parts)))
        self.assertTrue(fonts)
        self.assertEqual(fonts, {b"SkulGen-Noto-Sans", b"SkulGen-Noto-Sans-Bold"})

    def test_a_long_card_prints_whole_on_as_many_pages_as_it_needs(self):
        for template in ("classic", "clean"):
            rendered = pdf.render(_html(template, header={"motto": True, "address": True, "contacts": True},
                                        footer="Next term begins on Monday.\nFees are paid at the bursary only."))
            self.assertGreaterEqual(len(rendered.pages), 2, template)
            printed = _words(rendered)
            card = sample.report_card()
            for line in card.subjects:
                self.assertIn(line.subject, printed, template)
            for comment in (card.class_teacher_comment, card.principal_comment):
                self.assertIn(" ".join(comment.split()), printed, template)
            for number, box, left, right in _texts(rendered):
                self.assertGreaterEqual(box.position_x, left - 0.5, (template, number, box.text))
                self.assertLessEqual(box.position_x + box.width, right + 0.5, (template, number, box.text))

    def test_every_letter_is_drawn_in_skulgens_font(self):
        rendered = pdf.render(_html(card=dataclasses.replace(sample.report_card(), student_name=NAME)))
        for _number, box, _left, _right in _texts(rendered):
            self.assertEqual(box.style["font_family"][0], "SkulGen Noto Sans", box.text)
        printed = _words(rendered)
        self.assertIn(NAME, printed)
        for letter in LETTERS:
            self.assertIn(letter, printed)

    def test_a_document_loads_nothing_from_outside(self):
        import weasyprint

        fetcher = pdf._fetcher_class(weasyprint)()
        for address in ("http://169.254.169.254/latest/meta-data/", "https://example.com/logo.png", "file:///etc/passwd"):
            with self.assertRaises(ValueError, msg=address):
                fetcher.fetch(address)
        page = '<img src="http://127.0.0.1:9/x.png"><img src="file:///etc/hostname"><p>Still printed</p>'
        self.assertTrue(pdf.html_to_pdf(page).startswith(b"%PDF-"))
