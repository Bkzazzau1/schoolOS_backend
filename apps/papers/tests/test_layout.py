"""The paper and its marking scheme as HTML, and maths drawn for print. WeasyPrint itself is in test_real_pdf.py."""

import re
import unittest

from apps.designs.shared import Header
from apps.papers import maths, sealing
from apps.papers.markup import MATHS_COMMANDS
from apps.papers.models import QuestionPaper
from apps.papers.paper_html import Pictures, build

from .base import PapersTestCase, choice, paper_content, theory

HEADER = Header(school_name="BrightGate", motto="Light and truth", address="1 School Road", contacts=("0803",),
                main="#123456", logo=None)


def fake_maths(tex, size):
    return maths.Drawn(uri=f"data:image/svg+xml;base64,TEX{len(tex)}", width_pt=10, height_pt=12, depth_pt=3)


class LayoutTests(PapersTestCase):
    def html(self, paper_json, *, scheme=False, draft=True, last_page=None, draw=fake_maths):
        paper = QuestionPaper.objects.select_related("term__session", "class_subject__subject",
                                                     "class_subject__academic_class").get(id=paper_json["id"])
        document = sealing.open_paper(paper)
        look = Pictures({}, draw, 14.0 if paper.large_type else 11.0)
        return build(paper, document, HEADER, look, scheme=scheme, draft=draft, last_page=last_page)

    def full_paper(self):
        return self.new_paper(instructions="Write neatly.", content=paper_content(
            {"id": "sa", "title": "Section A", "questions": [
                choice("Which is prime?", ["4", "6", "7", "9"], 2, guide="Only 7 has two factors."),
                {"id": "tf", "type": "true_false", "text": "Zero is even.", "answer": True},
                {"id": "fl", "type": "fill", "text": "The capital of Nigeria is ____.", "answer": ["Abuja"]},
                {"id": "mt", "type": "matching", "text": "Match them.", "left": ["Dog", "Cat"], "right": ["Meow", "Bark"],
                 "answer": [1, 0]},
            ]},
            {"id": "sb", "title": "Section B", "answer": {"mode": "any", "count": 1}, "questions": [
                theory(r"Simplify \(\frac{3}{4} + \frac{1}{2}\).", [
                    {"id": "pa", "text": "Show the steps.", "marks": 2.5, "answer": "Common denominator 4.",
                     "space": {"kind": "graph", "cm": 8}},
                ]),
                {"id": "sh", "type": "short", "text": "Name a mammal.", "marks": 1, "answer": "A cow.",
                 "space": {"kind": "lines", "lines": 3}},
            ]},
        ))

    def test_the_pupils_copy_has_no_answers(self):
        html = self.html(self.full_paper())
        for answer in ("Abuja", "Only 7 has two factors", "Common denominator", "A cow", "Answer:", 'class="option right"'):
            self.assertNotIn(answer, html)
        self.assertIn("End of paper", html)
        self.assertIn("Admission no.", html)
        self.assertIn("Write neatly.", html)
        self.assertIn('content: "Turn over"', html)
        self.assertIn("Answer any 1 question in this section.", html)
        self.assertIn("Answer all the questions in this section.", html)
        self.assertIn("2½ marks", html)
        self.assertIn('class="graph" style="height:8cm"', html)
        self.assertEqual(html.count('class="line"'), 3)
        self.assertIn("True &nbsp;&nbsp;/&nbsp;&nbsp; False", html)
        self.assertIn('<span class="blank"></span>', html)

    def test_the_marking_scheme_has_every_answer(self):
        html = self.html(self.full_paper(), scheme=True)
        for answer in ("Abuja", "Only 7 has two factors", "Common denominator", "A cow", "1 → B, 2 → A", "C. 7",
                       "Marking scheme: not for pupils", "End of marking scheme"):
            self.assertIn(answer, html)
        self.assertNotIn("Admission no.", html)
        self.assertNotIn("Turn over", html)

    def test_maths_is_drawn_and_placed_on_the_line(self):
        html = self.html(self.full_paper())
        self.assertRegex(html, r'<img class="maths" alt="" src="data:image/svg\+xml;base64,TEX\d+" '
                               r'style="width:10\.00pt;height:12\.00pt;vertical-align:-3\.00pt">')

    def test_drafts_are_marked_and_the_last_page_says_no_more(self):
        paper = self.full_paper()
        self.assertIn("DRAFT: NOT APPROVED", self.html(paper))
        final = self.html(paper, draft=False, last_page=3)
        self.assertNotIn("DRAFT: NOT APPROVED", final)
        self.assertIn("@page :nth(3) { @bottom-right { content: none; } }", final)

    def test_the_header_and_details(self):
        html = self.html(self.full_paper())
        for shown in ("BrightGate", "Light and truth", "1 School Road", "First Term Examination", "2026/2027 session",
                      "Mathematics", "JSS 1A", "1 hour 30 minutes"):
            self.assertIn(shown, html)

    def test_large_print(self):
        paper = self.new_paper(largeType=True)
        self.assertIn("font-size: 14.0pt", self.html(paper))

    def test_words_are_escaped(self):
        paper = self.new_paper(content=paper_content({"id": "s", "questions": [choice("Is 3 < 4 & 5 > 2? <script>")]}))
        html = self.html(paper)
        self.assertIn("Is 3 &lt; 4 &amp; 5 &gt; 2? &lt;script&gt;", html)
        self.assertNotIn("<script>", html)


@unittest.skipUnless(maths.available(), "ziamath is not installed here")
class MathsTests(unittest.TestCase):
    def test_every_allowed_command_is_drawn_as_itself(self):
        import latex2mathml.converter

        takes_one = {"vec", "overline", "underline", "hat", "bar", "dot", "ddot", "overrightarrow", "tilde", "text",
                     "mathrm", "mathbf", "mathit", "sqrt"}
        takes_two = {"frac", "dfrac", "tfrac", "binom"}
        for name in sorted(MATHS_COMMANDS - {"begin", "end", "left", "right"}):
            tex = "\\" + name + ("{x}" if name in takes_one else "{1}{2}" if name in takes_two else " x")
            with self.subTest(name=name):
                self.assertNotIn("\\", latex2mathml.converter.convert(tex))
                self.assertIsNotNone(maths.draw(tex, 11.0))

    def test_a_fraction_is_taller_than_the_line_and_reaches_below_it(self):
        drawn = maths.draw(r"\frac{3}{4}", 11.0)
        self.assertTrue(drawn.uri.startswith("data:image/svg+xml;base64,"))
        self.assertGreater(drawn.height_pt, 15)
        self.assertGreater(drawn.depth_pt, 3)
        self.assertIsNotNone(re.match(r"^\d", f"{drawn.width_pt}"))
