"""Making an order, the check before ordering, approval and cancelling (docs/features/print.md 4.2, 6, 8)."""

import json

from apps.printing.models import PrintOrder, PrintOrderEvent, PrintSchoolSetting

from .base import SOUTH, PrintTestCase


class OrderTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.amina = self.pupil(self.primary, "Amina", "Bello")
        self.musa = self.pupil(self.primary, "Musa", "Danjuma")

    def test_the_owner_orders_the_released_cards_of_a_class_and_the_server_counts_and_prices_it(self):
        order = self.order()
        self.assertEqual((order["state"], order["reference"], order["quantity"]), ("draft", "PR-00001", 2))
        self.assertEqual([p["name"] for p in order["check"]["pupils"]], ["Amina Bello", "Musa Danjuma"])
        self.assertEqual(order["check"]["problems"], 0)
        self.assertEqual(order["options"], {"paper": "standard"})
        price = order["price"]
        # The placeholder list: ₦600 a card under 100, ₦5,000 delivery, half paid first.
        self.assertEqual((price["unitPriceMinor"], price["deliveryMinor"], price["totalMinor"]), (60000, 500000, 620000))
        self.assertEqual((price["depositPercent"], price["depositMinor"], price["placeholder"]), (50, 310000, True))
        self.assertFalse(price["final"])
        self.assertEqual(self.order()["reference"], "PR-00002")

    def test_tapping_twice_makes_one_order(self):
        body = {"requestId": "same", "product": "report_card", "termId": str(self.term.id),
                "classIds": [str(self.primary.id)]}
        first = self.post("orders/", body)
        again = self.post("orders/", body)
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(PrintOrder.objects.filter(school=self.school).count(), 1)
        # Someone else cannot reuse it to read that order.
        other = self.post("orders/", body, who=self.admin)
        self.assertEqual(other.status_code, 422)

    def test_the_app_cannot_set_a_price_a_state_a_quantity_or_an_approver(self):
        order = self.order(totalMinor=1, unitPriceMinor=1, state="awaiting_payment", quantity=500,
                           approvedBy=str(self.admin.id), discountMinor=600000)
        self.assertEqual((order["state"], order["quantity"], order["price"]["totalMinor"]), ("draft", 2, 620000))
        self.assertEqual(order["price"]["discountMinor"], 0)
        self.assertIsNone(PrintOrder.objects.get(id=order["id"]).approved_by)

    def test_the_printers_cost_never_reaches_the_school(self):
        order = self.order()
        ready = self.made(order)
        approved = self.act(order, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        for body in (order, ready, approved, self.get("products/").json(), self.get("orders/").json()):
            self.assertNotIn("cost", json.dumps(body).lower())

    def test_each_problem_is_fixed_or_the_pupil_left_out_on_purpose(self):
        self.pupil(self.primary, "Zainab", "Umar", release=False)
        self.pupil(self.primary, "Bala", "Sani", comments=False)
        self.no_photo.add(self.pupil(self.primary, "Hauwa", "Yusuf").id)
        self.pupil(self.primary, "Ibrahim", "Ali", card=False)
        order = self.order()
        problems = {p["name"]: [x["code"] for x in p["problems"]] for p in order["check"]["pupils"]}
        self.assertEqual(problems["Zainab Umar"], ["no_released_card"])
        self.assertEqual(problems["Bala Sani"], ["missing_comments"])
        self.assertEqual(problems["Hauwa Yusuf"], ["missing_photo"])
        self.assertEqual(problems["Ibrahim Ali"], ["no_released_card"])
        self.assertEqual(problems["Amina Bello"], [])
        self.assertEqual(order["check"]["problems"], 4)

        refused = self.post(f"orders/{order['id']}/submit/")
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "not_ready"))

        pupils = {p["name"]: p["studentId"] for p in order["check"]["pupils"]}
        self.assertEqual(self.post(f"orders/{order['id']}/leave-out/", {"studentId": pupils["Ibrahim Ali"]}).status_code, 422)
        for name in ("Zainab Umar", "Bala Sani", "Hauwa Yusuf", "Ibrahim Ali"):
            order = self.act(order, "leave-out", {"studentId": pupils[name], "reason": "Printed by hand this term."})
        self.assertEqual((order["quantity"], order["check"]["problems"], order["check"]["leftOut"]), (2, 0, 4))
        left = next(p for p in order["check"]["pupils"] if p["name"] == "Bala Sani")
        self.assertEqual((left["leftOut"], left["leftOutReason"]), (True, "Printed by hand this term."))
        self.assertEqual(left["leftOutBy"], self.owner.user.email)

        # Fixed later: put back in, and the check sees the fix.
        from apps.report_cards.models import ReportCard
        ReportCard.objects.filter(student__first_name="Bala").update(class_teacher_comment="Good.", principal_comment="Good.")
        order = self.act(order, "include", {"studentId": pupils["Bala Sani"]})
        order = self.act(order, "check")
        self.assertEqual((order["quantity"], order["check"]["problems"]), (3, 0))
        self.assertEqual(self.act(order, "submit")["state"], "awaiting_approval")
        actions = list(PrintOrderEvent.objects.filter(order_id=order["id"]).values_list("action", flat=True))
        self.assertEqual(actions.count("left_out"), 4)
        self.assertIn("included", actions)

    def test_a_subject_with_no_score_is_a_problem(self):
        self.add_subject(self.primary)
        self.pupil(self.primary, "Sadiq", "Lawal")
        order = self.order()
        problems = {p["name"]: [x["code"] for x in p["problems"]] for p in order["check"]["pupils"]}
        self.assertEqual(problems["Sadiq Lawal"], ["missing_scores"])

    def test_a_pupil_who_left_the_class_leaves_the_order_when_it_is_checked_again(self):
        order = self.order()
        from apps.students.models import EnrollmentStatus, StudentEnrollment
        StudentEnrollment.objects.filter(student=self.musa).update(status=EnrollmentStatus.WITHDRAWN)
        order = self.act(order, "check")
        self.assertEqual([p["name"] for p in order["check"]["pupils"]], ["Amina Bello"])
        self.assertEqual(order["quantity"], 1)

    def test_changing_a_draft(self):
        self.pupil(self.jss, "Kabir", "Abubakar")
        order = self.order()
        order = self.act(order, "change", {"classIds": [str(self.primary.id), str(self.jss.id)],
                                           "options": {"paper": "premium"}, "rush": True, "note": "Before Friday"})
        self.assertEqual((order["quantity"], order["options"], order["rush"], order["note"]),
                         (3, {"paper": "premium"}, True, "Before Friday"))
        # ₦900 premium x 3, plus a quarter for rush, plus delivery.
        self.assertEqual(order["price"]["rushMinor"], 67500)
        self.assertEqual(order["price"]["totalMinor"], 270000 + 67500 + 500000)
        self.assertEqual(self.post(f"orders/{order['id']}/change/", {"options": {"paper": "gold"}}).status_code, 422)
        self.assertEqual(self.post(f"orders/{order['id']}/change/", {"options": {"ink": "red"}}).status_code, 422)

    def test_unknown_terms_classes_and_products_are_refused(self):
        bad = {"requestId": "x1", "product": "report_card", "termId": str(self.term.id), "classIds": ["nope"]}
        self.assertEqual(self.post("orders/", bad).status_code, 422)
        self.assertEqual(self.post("orders/", {**bad, "requestId": "x2", "classIds": [str(self.primary.id)],
                                               "termId": "nope"}).status_code, 422)
        self.assertEqual(self.post("orders/", {**bad, "requestId": "x3", "classIds": [str(self.primary.id)],
                                               "product": "mugs"}).status_code, 422)
        self.assertEqual(self.post("orders/", {**bad, "requestId": "x4", "classIds": []}).status_code, 422)
        self.assertEqual(PrintOrder.objects.count(), 0)

    def test_sending_for_approval_then_approving_copies_the_price_onto_the_order(self):
        order = self.order()
        ready = self.made(order)
        self.assertEqual((ready["state"], ready["files"]["status"]), ("awaiting_approval", "ready"))
        approved = self.act(order, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        self.assertEqual(approved["state"], "awaiting_payment")
        self.assertTrue(approved["price"]["final"])
        stored = PrintOrder.objects.get(id=order["id"])
        self.assertEqual((stored.total_minor, stored.unit_price_minor, stored.approved_by), (620000, 60000, self.owner))
        self.assertTrue(stored.prices_placeholder)
        self.assertEqual(approved["approvedBy"], self.owner.user.email)
        self.assertEqual([e["action"] for e in approved["events"]], ["created", "submitted", "files_ready", "approved"])

    def test_approving_needs_the_price_the_person_saw(self):
        order = self.order()
        ready = self.made(order)
        stale = self.post(f"orders/{order['id']}/approve/", {"expectedTotalMinor": ready["price"]["totalMinor"] - 1})
        self.assertEqual((stale.status_code, stale.json()["code"]), (422, "price_changed"))
        self.assertIn("₦6,200", stale.json()["message"])
        self.assertEqual(self.post(f"orders/{order['id']}/approve/", {}).status_code, 422)
        self.assertEqual(PrintOrder.objects.get(id=order["id"]).state, "awaiting_approval")

    def test_files_must_be_ready_before_approval(self):
        order = self.order()
        self.act(order, "submit")
        refused = self.post(f"orders/{order['id']}/approve/", {"expectedTotalMinor": 620000})
        self.assertEqual((refused.status_code, refused.json()["code"]), (422, "not_ready"))

    def test_returning_to_draft_and_sending_again_makes_the_files_again(self):
        order = self.order()
        self.made(order)
        back = self.act(order, "return", {"reason": "Add JSS 1A"})
        self.assertEqual((back["state"], back["files"]["status"]), ("draft", "none"))
        again = self.made(order)
        self.assertEqual(again["files"]["status"], "ready")
        self.assertEqual(PrintOrder.objects.get(id=order["id"]).files_round, 2)

    def test_cancelling(self):
        order = self.order()
        self.assertEqual(self.post(f"orders/{order['id']}/cancel/", {}).status_code, 422)
        self.assertEqual(self.act(order, "cancel", {"reason": "Ordered twice"})["state"], "cancelled")
        self.assertEqual(self.post(f"orders/{order['id']}/submit/").status_code, 422)

    def test_once_printing_has_started_only_skulgen_cancels(self):
        order = self.order()
        PrintOrder.objects.filter(id=order["id"]).update(state="in_production")
        refused = self.post(f"orders/{order['id']}/cancel/", {"reason": "Too late"})
        self.assertEqual(refused.status_code, 422)
        self.assertFalse(self.detail(order)["may"]["cancel"])

    def test_the_history_is_never_changed_or_deleted(self):
        order = self.order()
        event = PrintOrderEvent.objects.filter(order_id=order["id"]).first()
        event.reason = "changed"
        with self.assertRaises(ValueError):
            event.save()
        with self.assertRaises(ValueError):
            event.delete()


class WhoMayTests(PrintTestCase):
    def setUp(self):
        super().setUp()
        self.pupil(self.primary, "Amina", "Bello")
        self.pupil(self.jss, "Kabir", "Abubakar")

    def test_the_administrator_prepares_orders_but_approves_only_with_the_owners_duty(self):
        order = self.order(who=self.admin)
        ready = self.made(order, who=self.admin)
        body = {"expectedTotalMinor": ready["price"]["totalMinor"]}
        self.assertFalse(self.detail(order, who=self.admin)["may"]["approve"])
        self.assertEqual(self.post(f"orders/{order['id']}/approve/", body, who=self.admin).status_code, 403)
        self.give_duty(self.admin, "printing.approve")
        self.assertEqual(self.act(order, "approve", body, who=self.admin)["state"], "awaiting_payment")

    def test_after_approval_only_an_approver_cancels(self):
        order = self.order(who=self.admin)
        ready = self.made(order, who=self.admin)
        self.act(order, "approve", {"expectedTotalMinor": ready["price"]["totalMinor"]})
        self.assertEqual(self.post(f"orders/{order['id']}/cancel/", {"reason": "x"}, who=self.admin).status_code, 403)
        self.assertEqual(self.act(order, "cancel", {"reason": "Changed our mind"})["state"], "cancelled")

    def test_the_principal_orders_only_with_the_owners_duty_and_only_secondary_classes(self):
        self.assertEqual(self.get("orders/", who=self.principal).status_code, 403)
        self.give_duty(self.principal, "printing.order")
        secondary = self.order(classes=[self.jss], who=self.principal)
        self.assertEqual(secondary["quantity"], 1)
        body = {"requestId": "p2", "product": "report_card", "termId": str(self.term.id),
                "classIds": [str(self.primary.id)]}
        self.assertEqual(self.post("orders/", body, who=self.principal).status_code, 422)
        owners = self.order(classes=[self.primary])
        listed = [o["id"] for o in self.get("orders/", who=self.principal).json()["orders"]]
        self.assertEqual(listed, [secondary["id"]])
        self.assertEqual(self.get(f"orders/{owners['id']}/", who=self.principal).status_code, 404)
        ready = self.made(secondary, who=self.principal)
        refused = self.post(f"orders/{secondary['id']}/approve/", {"expectedTotalMinor": ready["price"]["totalMinor"]},
                            who=self.principal)
        self.assertEqual(refused.status_code, 403)

    def test_nobody_else_in_the_school_and_nobody_from_another_school(self):
        for role in ("teacher", "accountant", "parent", "student", "driver", "staff"):
            self.assertEqual(self.get("orders/", who=self.members[role]).status_code, 403, role)
        order = self.order()
        self.assertEqual(self.get(f"orders/{order['id']}/", who=self.other_owner).status_code, 403)
        PrintSchoolSetting.objects.create(school=self.other_school, enabled=True)
        response = self.get(f"orders/{order['id']}/", who=self.other_owner, school=self.other_school)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.get("orders/", who=self.other_owner, school=self.other_school).json()["orders"], [])

    def test_someone_limited_to_one_campus_sees_and_orders_only_that_campus(self):
        self.limit(self.admin, SOUTH)
        primary = self.order(classes=[self.primary])
        body = {"requestId": "c1", "product": "report_card", "termId": str(self.term.id),
                "classIds": [str(self.primary.id)]}
        self.assertEqual(self.post("orders/", body, who=self.admin).status_code, 422)
        self.assertEqual(self.get(f"orders/{primary['id']}/", who=self.admin).status_code, 404)
        self.assertEqual(self.post(f"orders/{primary['id']}/cancel/", {"reason": "x"}, who=self.admin).status_code, 404)
        self.assertEqual(self.order(classes=[self.jss], who=self.admin)["quantity"], 1)

    def test_when_the_owner_takes_away_the_administrators_print_screen_orders_close_to_them(self):
        from apps.access.models import MembershipActivity
        MembershipActivity.objects.create(membership=self.admin, activity="administrator.printing", effect="block")
        self.assertEqual(self.get("orders/", who=self.admin).status_code, 403)

    def test_nothing_until_skulgen_turns_printing_on_for_the_school(self):
        PrintSchoolSetting.objects.filter(school=self.school).update(enabled=False)
        for path in ("products/", "orders/"):
            response = self.get(path)
            self.assertEqual((response.status_code, response.json()["code"]), (403, "print_not_open"))

    def test_products_show_the_schools_prices_and_choices(self):
        products = self.get("products/").json()["products"]
        # By name: the exam sheets (test_sheet_orders.py), plastic ID cards (test_id_card_orders.py) and the report
        # cards.
        self.assertEqual([p["code"] for p in products],
                         ["answer_booklet", "answer_sheet", "graph_sheet", "objective_sheet", "id_card", "report_card"])
        products = [p for p in products if p["kind"] == "report_card"]
        prices = products[0]["prices"]
        self.assertEqual([(p["minQuantity"], p["maxQuantity"], p["unitPriceMinor"]) for p in prices],
                         [(1, 99, 60000), (100, 499, 50000), (500, None, 45000)])
        self.assertTrue(all(p["placeholder"] for p in prices))
        by_paper = products[0]["pricesByOptions"]
        self.assertEqual(set(by_paper), {"paper=standard", "paper=premium"})
        self.assertEqual([p["unitPriceMinor"] for p in by_paper["paper=premium"]], [90000, 80000, 70000])
        self.assertEqual(by_paper["paper=standard"], prices)
        self.assertEqual(set(products[0]["options"]["paper"]["choices"]), {"standard", "premium"})
