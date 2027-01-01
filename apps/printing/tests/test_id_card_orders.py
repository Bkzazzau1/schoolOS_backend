"""Plastic student ID cards ordered from SkulGen Print: the design sets the sides and the price, pupils without a
photograph or no longer at the school are caught first, each class's cards are drawn for a card printer and issued
as not valid yet, and they become valid only once the school says they arrived."""

import io
from datetime import timedelta
from unittest import mock

from django.db import transaction
from django.utils import timezone

from apps.designs import id_cards, services as design_services
from apps.designs.models import IssuedDocument
from apps.designs.sources import id_card_pupils
from apps.printing import id_card_orders, jobs, states
from apps.printing.constants import State
from apps.printing.models import PrintOrder, PrintOrderItem
from apps.students.models import StudentStatus
from apps.sync.models import SyncRecord

from .base import PrintTestCase


def pages_pdf(count: int) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(max(count, 1)):
        writer.add_blank_page(width=258, height=170)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def page_count(data: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(data)).pages)


def later() -> str:
    return (timezone.localdate() + timedelta(days=200)).isoformat()


class IdCardOrderTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.drawn: list[str] = []
        patch = mock.patch("apps.designs.pdf.htmls_to_pdf", side_effect=self.draw_many)
        patch.start()
        self.addCleanup(patch.stop)
        self.amina = self.pupil(self.primary, "Amina", "Bello", card=False)
        self.musa = self.pupil(self.primary, "Musa", "Danjuma", card=False)
        self.zainab = self.pupil(self.jss, "Zainab", "Umar", card=False)

    def draw(self, html_text):
        """Stands in for WeasyPrint: as many pages as the cards have sides, and what they say kept to read."""
        self.drawn.append(html_text)
        return pages_pdf(html_text.count('<div class="page'))

    def draw_many(self, htmls):
        self.drawn.extend(htmls)
        return pages_pdf(sum(h.count('<div class="page') for h in htmls))

    def publish(self, section=None, **settings):
        design_id = f"id_card:{section}" if section else "id_card"
        document = {"format": 1, "product": "id_card", "template": "classic",
                    "settings": {"header": {"logo": False}, "back": {"address": False, "contacts": False},
                                 "expiresOn": later(), **settings}}
        SyncRecord.objects.update_or_create(
            school=self.school, entity_type="school_design", entity_id=design_id,
            defaults={"payload": {"name": "Our ID card", "design": document, **({"section": section} if section else {})}},
        )
        design_services.publish(self.owner, design_id)

    def cards(self, classes=None, status=201, **over):
        self._requests += 1
        body = {"requestId": f"card-{self._requests}", "product": "id_card", "termId": str(self.term.id),
                "classIds": [str(c.id) for c in (classes or [self.primary])], **over}
        response = self.post("orders/", body)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def problems(self, order) -> dict[str, list[str]]:
        return {p["name"]: [x["code"] for x in p["problems"]] for p in order["check"]["pupils"]}

    def issued(self, student) -> list[IssuedDocument]:
        return list(IssuedDocument.objects.filter(school=self.school, kind="id_card", subject_id=str(student.id))
                    .order_by("subject_version"))

    def model(self, order) -> PrintOrder:
        return PrintOrder.objects.get(id=order["id"])

    def dispatch(self, order):
        """SkulGen accepts the order without payment (placeholder prices), has it printed and sends it out."""
        self.approved(order)
        with transaction.atomic():
            found = PrintOrder.objects.select_for_update().get(id=order["id"])
            found.deposit_waived_reason = found.balance_waived_reason = "Test: prices are placeholders."
            found.save(update_fields=["deposit_waived_reason", "balance_waived_reason"])
            for to_state in (State.CONFIRMED, State.ASSIGNED, State.IN_PRODUCTION, State.QUALITY_CHECK,
                             State.DISPATCHED):
                states.move(found, to_state, by=states.STAFF, action="test")

    def paper_card(self, student):
        """A card the office printed itself, before the order."""
        pupils = id_card_pupils(self.owner, student_ids=[str(student.id)])
        return id_cards.make(self.owner, pupils, layout="sheet").documents[0]

    # -- what can be ordered ------------------------------------------------------------------------------------

    def test_plastic_id_cards_can_be_ordered_at_placeholder_prices_set_by_their_sides(self):
        products = {p["code"]: p for p in self.get("products/").json()["products"]}
        cards = products["id_card"]
        self.assertEqual((cards["kind"], cards["unit"], cards["name"]), ("id_card", "card", "Plastic ID cards"))
        self.assertEqual(cards["options"]["sides"]["setBy"], "design")
        self.assertEqual(set(cards["pricesByOptions"]), {"sides=one", "sides=two"})
        self.assertTrue(all(band["placeholder"] for bands in cards["pricesByOptions"].values() for band in bands))

    def test_no_order_without_a_design_whose_cards_are_valid_until_a_date_still_to_come(self):
        refused = self.cards(status=422)
        self.assertEqual(refused["message"],
                         "The ID card design (Primary): Choose the date these ID cards stop being valid.")
        self.assertFalse(PrintOrder.objects.filter(school=self.school).exists())

    def test_the_design_sets_the_sides_and_a_pupil_without_a_photograph_is_a_problem(self):
        self.publish()
        self.no_photo.add(self.musa.id)
        order = self.cards()
        self.assertEqual((order["options"], order["quantity"], order["unit"]), ({"sides": "two"}, 2, "card"))
        self.assertEqual(order["kind"], "id_card")
        self.assertEqual(self.problems(order), {"Amina Bello": [], "Musa Danjuma": ["missing_photo"]})
        # ₦1,100 a two-sided card under 500 (a placeholder).
        self.assertEqual(order["price"]["unitPriceMinor"], 110000)
        self.assertEqual(self.post(f"orders/{order['id']}/submit/").status_code, 422)

        self.publish(back={"show": False, "address": False, "contacts": False}, photo=False)
        again = self.act(order, "check")
        self.assertEqual(again["options"], {"sides": "one"})
        self.assertEqual(again["price"]["unitPriceMinor"], 80000)
        self.assertEqual(self.problems(again), {"Amina Bello": [], "Musa Danjuma": []})
        # The school cannot choose the sides itself.
        changed = self.act(order, "change", {"options": {"sides": "two"}})
        self.assertEqual(changed["options"], {"sides": "one"})

    def test_a_pupil_no_longer_at_the_school_gets_no_card(self):
        self.publish()
        type(self.musa).objects.filter(id=self.musa.id).update(status=StudentStatus.WITHDRAWN)
        order = self.cards()
        self.assertEqual(self.problems(order)["Musa Danjuma"], ["not_at_school"])
        self.assertEqual(order["check"]["pupils"][1]["problems"][0]["message"],
                         "Not a pupil at the school now, so no ID card can be made.")
        self.act(order, "leave-out", {"studentId": str(self.musa.id), "reason": "Has left"})
        self.assertEqual(self.made(order)["files"]["status"], "ready")

    def test_classes_whose_designs_differ_on_the_back_are_ordered_apart(self):
        self.publish()
        self.publish("primary", back={"show": False, "address": False, "contacts": False})
        refused = self.cards([self.primary, self.jss], status=422)
        self.assertIn("one prints a back and one does not", refused["message"])
        self.assertEqual(self.cards([self.primary])["options"], {"sides": "one"})
        self.assertEqual(self.cards([self.jss])["options"], {"sides": "two"})

    # -- the files ------------------------------------------------------------------------------------------------

    def test_each_class_gets_a_file_of_its_cards_for_a_card_printer_issued_as_not_valid_yet(self):
        self.publish()
        order = self.cards([self.primary, self.jss])
        made = self.made(order)
        self.assertEqual(made["files"]["status"], "ready", made["files"]["error"])
        primary, jss = made["files"]["items"]
        self.assertEqual((primary["className"], primary["copies"], primary["pages"]), ("Primary 5A", 2, 4))
        self.assertEqual((jss["className"], jss["copies"], jss["pages"]), ("JSS 1A", 1, 2))
        self.assertEqual(page_count(self.file_bytes(order, primary)), 4)
        # One side a page with bleed, in the class list's order.
        html = next(h for h in self.drawn if "Amina" in h)
        self.assertLess(html.index("Amina Bello"), html.index("Musa Danjuma"))
        self.assertIn("size: 91.60mm 59.98mm", html)
        for student in (self.amina, self.musa, self.zainab):
            (card,) = self.issued(student)
            self.assertEqual(card.status, IssuedDocument.Status.PENDING)
            item = PrintOrderItem.objects.get(order_id=order["id"], student_id=str(student.id))
            self.assertEqual((item.issued_document_id, item.card_version), (str(card.id), card.subject_version))
        self.client.logout()
        self.assertContains(self.client.get(f"/verify/{self.issued(self.amina)[0].token}/"), "not valid yet")

    def test_a_class_of_more_than_a_hundred_comes_in_parts(self):
        self.publish()
        with mock.patch.object(id_card_orders, "ID_CARDS_AT_ONCE", 1):
            made = self.made(self.cards())
        parts = made["files"]["items"]
        self.assertEqual([(f["part"], f["parts"], f["copies"]) for f in parts], [(1, 2, 1), (2, 2, 1)])

    def test_files_made_again_cancel_the_cards_of_the_first_files(self):
        self.publish()
        order = self.cards()
        self.made(order)
        (first,) = self.issued(self.amina)
        self.act(order, "return", {"reason": "One more pupil"})
        first.refresh_from_db()
        self.assertEqual(first.status, IssuedDocument.Status.CANCELLED)
        self.assertFalse(PrintOrderItem.objects.filter(order_id=order["id"]).exclude(issued_document_id="").exists())
        self.made(order)
        cards = self.issued(self.amina)
        self.assertEqual([c.status for c in cards], [IssuedDocument.Status.CANCELLED, IssuedDocument.Status.PENDING])

    def test_a_design_whose_date_passed_before_the_files_were_made_sends_the_order_back(self):
        self.publish()
        order = self.cards()
        self.act(order, "submit")
        published = SyncRecord.objects.get(school=self.school, entity_type="school_design_published", entity_id="id_card")
        published.payload["design"]["settings"]["expiresOn"] = (timezone.localdate() - timedelta(days=1)).isoformat()
        published.save()
        jobs.drain()
        made = self.detail(order)
        self.assertEqual(made["state"], "draft")
        self.assertIn("Primary 5A: The ID cards' expiry date has passed", made["files"]["error"])
        self.assertEqual(self.issued(self.amina), [])
        # Checked again, it says so before any file is made.
        refused = self.post(f"orders/{order['id']}/submit/")
        self.assertEqual(refused.status_code, 422)
        self.assertIn("The ID card design (Primary): The ID cards' expiry date has passed", refused.json()["message"])

    def test_the_printer_is_told_the_card_size_the_bleed_and_the_sides(self):
        self.publish()
        order = self.model(self.cards())
        lines = id_card_orders.job_lines(order)
        self.assertIn("85.6 x 53.98 mm", lines[0])
        self.assertIn("3 mm of bleed", lines[1])
        self.assertEqual(lines[2], "Both sides: each card's front, then its back")

    # -- delivered, or never -------------------------------------------------------------------------------------

    def test_delivered_cards_become_valid_and_the_pupils_other_cards_stop_being_valid(self):
        self.publish()
        paper = self.paper_card(self.amina)
        order = self.cards()
        self.dispatch(order)
        (_paper, plastic) = self.issued(self.amina)
        self.assertEqual(plastic.status, IssuedDocument.Status.PENDING)
        self.assertEqual(self.detail(order)["check"]["pupils"][0]["copyReplaced"], False)
        self.act(order, "confirm-delivery", {"note": "All here"})
        paper.refresh_from_db()
        plastic.refresh_from_db()
        self.assertEqual((paper.status, plastic.status), (IssuedDocument.Status.REPLACED, IssuedDocument.Status.VALID))
        (musa,) = self.issued(self.musa)
        self.assertEqual(musa.status, IssuedDocument.Status.VALID)
        self.client.logout()
        self.assertContains(self.client.get(f"/verify/{plastic.token}/"), "This is a genuine student ID card")
        self.assertContains(self.client.get(f"/verify/{paper.token}/"), "This ID card has been replaced")

    def test_a_cancelled_order_cancels_its_cards(self):
        self.publish()
        order = self.cards()
        self.approved(order)
        self.act(order, "cancel", {"reason": "Ordered by mistake"})
        for student in (self.amina, self.musa):
            (card,) = self.issued(student)
            self.assertEqual(card.status, IssuedDocument.Status.CANCELLED)

    def test_approving_accepts_cards_not_valid_yet_as_current(self):
        self.publish()
        order = self.cards()
        ready = self.made(order)
        approved = self.act(order, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        self.assertEqual(approved["state"], "awaiting_payment")
        self.assertFalse(any(p["copyReplaced"] for p in approved["check"]["pupils"]))
        # A card that was cancelled since is out of date.
        (card,) = self.issued(self.amina)
        IssuedDocument.objects.filter(id=card.id).update(status=IssuedDocument.Status.CANCELLED)
        self.assertTrue(self.detail(order)["check"]["pupils"][0]["copyReplaced"])
