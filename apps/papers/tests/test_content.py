from django.test import SimpleTestCase

from apps.core.errors import Rejected
from apps.papers import content, markup

from .base import choice, paper_content, theory


class MarkupTests(SimpleTestCase):
    def test_styles_maths_and_blanks(self):
        pieces = markup.pieces(r"Find **x** when \(x^2 = 9\) and *y* is __y__: ____")
        kinds = [(p["t"], p.get("v"), p.get("b"), p.get("i"), p.get("u")) for p in pieces]
        self.assertIn(("text", "x", True, False, False), kinds)
        self.assertIn(("maths", "x^2 = 9", False, False, False), kinds)
        self.assertIn(("text", "y", False, True, False), kinds)
        self.assertIn(("text", "y", False, False, True), kinds)
        self.assertEqual(pieces[-1], {"t": "blank", "n": 1})

    def test_a_lone_or_spaced_marker_is_printed_as_it_is(self):
        self.assertEqual(markup.plain("2 * 3 * 4"), "2 * 3 * 4")
        self.assertEqual(markup.plain("**not closed"), "**not closed")
        self.assertEqual(markup.plain(r"a \*b\* c"), "a *b* c")
        self.assertEqual(markup.plain("snake_case"), "snake_case")

    def test_a_style_does_not_run_over_a_new_line(self):
        pieces = markup.pieces("**one\ntwo**")
        self.assertTrue(all(not p.get("b") for p in pieces))

    def test_blanks_are_numbered(self):
        self.assertEqual(markup.blank_count("The ___ sat on the _____."), 2)

    def test_only_maths_skulgen_can_print(self):
        self.assertEqual(markup.check(r"\(\frac{1}{2} + \sqrt[3]{8}\)"), "")
        self.assertIn("not one of the maths", markup.check(r"\(\input{secret}\)"))
        self.assertIn("not closed", markup.check(r"\(\frac{1}{2\)"))
        self.assertIn("layout", markup.check(r"\(\begin{tabular}x\end{tabular}\)"))
        self.assertIn("no \\)", markup.check(r"Half is \(\frac{1}{2}"))
        self.assertEqual(markup.check(r"\(\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}\)"), "")


class CleanTests(SimpleTestCase):
    def test_a_full_paper_is_kept_and_its_marks_added_up(self):
        document = content.clean(paper_content())
        marks = content.marks(document)
        # Section A: two objective questions of 1 mark; section B: answer any 1 of (2 + 1.5 + 2.5 = 6) and 3.
        self.assertEqual(marks["sections"], [2, 6])
        self.assertEqual(marks["total"], 8)
        self.assertEqual(content.problems(document), [])

    def test_a_half_mark_is_allowed_but_not_a_quarter(self):
        document = content.clean(paper_content({"id": "s", "questions": [choice(marks=2.5)]}))
        self.assertEqual(content.marks(document)["total"], 2.5)
        with self.assertRaises(Rejected):
            content.clean(paper_content({"id": "s", "questions": [choice(marks=2.25)]}))
        with self.assertRaises(Rejected):
            content.clean(paper_content({"id": "s", "questions": [choice(marks=0)]}))

    def test_an_unfinished_paper_is_kept_with_what_is_missing(self):
        document = content.clean(paper_content(
            {"id": "s", "title": "Objective", "questions": [
                choice(answer=None), choice(options=["Only one"]),
                {"id": "f1", "type": "fill", "text": "No blank here", "answer": []},
                {"id": "m1", "type": "matching", "left": ["a", "b"], "right": ["x", "y"], "answer": [1]},
                {"id": "t1", "type": "true_false", "text": "The sun is a star."},
                {"id": "q9", "type": "short", "text": r"Bad maths \(\nope\)"},
            ]},
            {"id": "e", "title": "Empty", "questions": []},
        ))
        problems = content.problems(document)
        self.assertIn("Objective, question 1: choose the right option.", problems)
        self.assertIn("Objective, question 2: give it at least 2 options.", problems)
        self.assertTrue(any("question 3: put a blank" in p for p in problems))
        self.assertIn("Objective, question 4: match every item in column A.", problems)
        self.assertIn("Objective, question 5: say whether it is true or false.", problems)
        self.assertTrue(any("question 6: \\nope is not one of the maths" in p for p in problems))
        self.assertIn("Objective, question 6: give it marks.", problems)
        self.assertIn("Empty: add its questions.", problems)

    def test_the_shape_of_a_paper_is_checked(self):
        for bad in (
            {"sections": "no"},
            paper_content({"id": "s", "questions": [{"id": "x", "type": "essay"}]}),
            paper_content({"id": "s", "questions": [choice(id="same"), choice(id="same")]}),
            paper_content({"id": "s", "questions": [choice(options=["1", "2", "3", "4", "5", "6"])]}),
            paper_content({"id": "s", "questions": [theory(parts=[{"id": "a", "parts": [{"id": "b", "parts": [
                {"id": "c", "marks": 1}]}]}])]}),
            paper_content({"id": "s", "questions": [choice(table=[["a", "b"], ["c"]])]}),
            paper_content({"id": "s", "questions": [choice(picture={"asset": "not-an-id"})]}),
            paper_content({"id": "s", "answer": {"mode": "any"}, "questions": [choice()]}),
        ):
            with self.subTest(bad=str(bad)[:80]), self.assertRaises(Rejected):
                content.clean(bad)

    def test_a_topic_must_be_the_subjects_own(self):
        with self.assertRaises(Rejected):
            content.clean(paper_content({"id": "s", "questions": [choice(topicId="elsewhere")]}), topic_ids={"mine"})
        document = content.clean(paper_content({"id": "s", "questions": [choice(topicId="mine")]}), topic_ids={"mine"})
        self.assertEqual(document["sections"][0]["questions"][0]["topicId"], "mine")

    def test_answer_any_more_than_there_are_is_a_problem(self):
        document = content.clean(paper_content({"id": "s", "answer": {"mode": "any", "count": 3}, "questions": [choice()]}))
        self.assertTrue(any("more answers than it has questions" in p for p in content.problems(document)))

    def test_a_question_with_parts_gets_its_marks_from_them(self):
        question = content.clean(paper_content({"id": "s", "questions": [theory()]}))["sections"][0]["questions"][0]
        self.assertIsNone(question["marks"])
        self.assertEqual(content.as_marks(content.question_halves(question)), 6)
