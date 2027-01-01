"""An assignment's due date comes from a text field in the app: whatever arrives is refused in words, never
as a server error (a 500 holds every later upload from that teacher's phone)."""

import datetime
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.assignments.services import _parse_due
from apps.core.errors import Rejected

TERM = SimpleNamespace(starts_on=datetime.date(2027, 1, 4), ends_on=datetime.date(2027, 4, 2))


class DueDateTests(SimpleTestCase):
    def test_a_well_formed_but_impossible_date_is_refused_in_words(self):
        for raw in ("2027-02-30T16:00", "2027-02-10T25:00", "2027-13-01T09:00"):
            with self.subTest(raw=raw), self.assertRaisesMessage(Rejected, "a real date and time"):
                _parse_due(raw, TERM)

    def test_text_that_is_not_a_date_is_refused(self):
        with self.assertRaisesMessage(Rejected, "a real date and time"):
            _parse_due("Friday 4pm", TERM)

    def test_a_real_date_inside_the_term_is_kept(self):
        self.assertEqual(_parse_due("2027-02-26T16:00", TERM).date(), datetime.date(2027, 2, 26))

    def test_outside_the_term_is_refused(self):
        with self.assertRaisesMessage(Rejected, "inside the academic term"):
            _parse_due("2027-05-01T09:00", TERM)
