"""The design format itself (apps/designs/format.py), and the examples both repositories test against."""

import json
from pathlib import Path

from django.test import SimpleTestCase

from apps.core.errors import Rejected
from apps.designs import colours, format as design_format, templates

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class FormatTests(SimpleTestCase):
    def test_every_example_is_complete_and_reads_back_as_itself(self):
        paths = sorted(EXAMPLES.glob("*.json"))
        self.assertGreaterEqual(len(paths), 2)
        for path in paths:
            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(design_format.normalize(document), document, path.name)

    def test_every_refused_example_is_refused(self):
        paths = sorted((EXAMPLES / "refused").glob("*.json"))
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            with self.assertRaises(Rejected, msg=path.name):
                design_format.normalize(json.loads(path.read_text(encoding="utf-8")))

    def test_a_template_alone_gives_its_starting_settings(self):
        for template in templates.TEMPLATES.values():
            document = design_format.normalize({"format": 1, "product": template.product, "template": template.key})
            self.assertEqual(document["settings"], dict(template.defaults), template.key)

    def test_the_starting_settings_are_never_changed_by_a_design(self):
        design_format.normalize({"format": 1, "product": "report_card", "template": "classic",
                                 "settings": {"header": {"motto": True}, "labels": {"ca": "C.A."}}})
        defaults = templates.TEMPLATES[("report_card", "classic")].defaults
        self.assertFalse(defaults["header"]["motto"])
        self.assertEqual(defaults["labels"]["ca"], "CA")

    def test_the_checksum_ignores_key_order(self):
        one = {"format": 1, "product": "report_card", "template": "classic", "settings": {"title": "A", "footer": "B"}}
        other = {"settings": {"footer": "B", "title": "A"}, "template": "classic", "product": "report_card", "format": 1}
        self.assertEqual(
            design_format.checksum(design_format.normalize(one)), design_format.checksum(design_format.normalize(other))
        )

    def test_text_is_tidied_and_nigerian_letters_kept(self):
        document = design_format.normalize({
            "format": 1, "product": "report_card", "template": "classic",
            "settings": {"title": "  Ƙimar   ɗalibi  ", "labels": {"exam": "Ìdánwò ọdún"}, "footer": " a  b \n c "},
        })
        self.assertEqual(document["settings"]["title"], "Ƙimar ɗalibi")
        self.assertEqual(document["settings"]["labels"]["exam"], "Ìdánwò ọdún")
        self.assertEqual(document["settings"]["footer"], "a b\nc")
        self.assertEqual(design_format.normalize({**document, "settings": {"mainColour": "#0b5d3b"}})["settings"]["mainColour"], "#0B5D3B")


class ColourTests(SimpleTestCase):
    def test_the_ready_made_schemes_match_the_appearance_records(self):
        from apps.structure.constants import THEMES

        self.assertEqual(set(colours.THEME_COLOURS), set(THEMES))

    def test_contrast_is_the_wcag_ratio(self):
        self.assertAlmostEqual(colours.contrast("#000000", "#FFFFFF"), 21.0, places=2)
        self.assertAlmostEqual(colours.contrast("#777777", "#777777"), 1.0, places=2)

    def test_the_schools_colours_come_from_its_scheme_or_its_own(self):
        self.assertEqual(colours.school_colours(None), colours.THEME_COLOURS["skulgen"])
        self.assertEqual(colours.school_colours({"themeId": "ocean"}), ("#152B4D", "#A8D7FF"))
        own = {"themeId": "custom", "primaryArgb": 0xFF112233, "accentArgb": 0xFFEEDDCC}
        self.assertEqual(colours.school_colours(own), ("#112233", "#EEDDCC"))
        self.assertEqual(colours.design_colours({"mainColour": "#0B5D3B", "accentColour": None}, own), ("#0B5D3B", "#EEDDCC"))
