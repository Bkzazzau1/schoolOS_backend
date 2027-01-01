"""Real PDFs, where WeasyPrint and ziamath are installed (the live server; a developer's WSL). Skipped elsewhere."""

import io
import unittest

from apps.designs import shared
from apps.papers import maths, pdf
from apps.papers.models import QuestionPaper

from .base import PapersTestCase, choice, paper_content, theory


def pages_text(data: bytes) -> list[str]:
    from pypdf import PdfReader

    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]


@unittest.skipUnless(shared.available() and maths.available(), "WeasyPrint or ziamath is not installed here")
class RealPdfTests(PapersTestCase):
    def long_paper(self):
        objective = [choice(rf"What is \(\frac{{{n}}}{{2}} + {n}\)?", [str(n), str(n + 1), str(n + 2), str(n + 3)], 1)
                     for n in range(1, 41)]
        return self.new_paper(instructions="Answer in the spaces provided.", content=paper_content(
            {"id": "sa", "title": "Section A: Objective", "questions": objective},
            {"id": "sb", "title": "Section B: Theory", "questions": [
                theory(r"Given \(y = x^2 - 5x + 6\):", [
                    {"id": "pa", "text": "Draw the graph for x from 0 to 5.", "marks": 6, "space": {"kind": "graph", "cm": 10}},
                    {"id": "pb", "text": r"Find the roots. \(\sqrt{b^2 - 4ac}\)", "marks": 4, "answer": r"\(x = 2\) or \(x = 3\)"},
                ]),
            ]},
        ))

    def paper_row(self, paper):
        return QuestionPaper.objects.select_related("term__session", "class_subject__subject",
                                                    "class_subject__academic_class", "school").get(id=paper["id"])

    def test_a_paper_prints_with_page_numbers_and_turn_over(self):
        data = pdf.make(self.paper_row(self.long_paper()), part="paper")
        self.assertTrue(data.startswith(b"%PDF"))
        texts = pages_text(data)
        count = len(texts)
        self.assertGreater(count, 1)
        for number, text in enumerate(texts, start=1):
            self.assertIn(f"Page {number} of {count}", text)
            if number < count:
                self.assertIn("Turn over", text)
        self.assertNotIn("Turn over", texts[-1])
        self.assertIn("END OF PAPER", texts[-1])
        self.assertIn("DRAFT", texts[0])
        self.assertNotIn("x = 2", "".join(texts))

    def test_the_marking_scheme_prints(self):
        texts = pages_text(pdf.make(self.paper_row(self.long_paper()), part="scheme"))
        self.assertIn("Marking scheme", texts[0])
        self.assertIn("END OF MARKING SCHEME", texts[-1])

    def test_an_approved_paper_is_not_marked_draft(self):
        paper = self.approved()
        texts = pages_text(pdf.make(self.paper_row(paper), part="paper"))
        self.assertNotIn("DRAFT", "".join(texts))
