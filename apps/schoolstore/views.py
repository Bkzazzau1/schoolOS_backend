"""The Finance Office's view of what families owe the school store: who owes what, their store account numbers, payments taken at the
counter for things bought on account, refunds of store credit, asking again for a store account the provider did not make - and the
orders parents place in the app (see orders.py): turning ordering on, handing a paid order over, cancelling one."""

from django.db.models import Sum
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from apps.receivables.http import ReceivablesView, body, found, paging, uuid_arg
from apps.receivables.models import Family
from apps.owner.jobs import campus
from apps.receivables.permissions import acting_membership

from . import accounts, ledger, orders
from .ledger import StoreRefused
from .models import ChargeStatus, StoreCharge, StoreCreditEntry


class StoreView(ReceivablesView):
    def handle_exception(self, exc):
        if isinstance(exc, StoreRefused):
            return Response({"code": exc.code, "message": exc.message}, status=400)
        return super().handle_exception(exc)


def _family(membership, family_id) -> Family:
    """One of the school's families; another campus's looks, to someone limited to one campus, like no family at all."""
    family = found(Family.objects.filter(school=membership.school, id=uuid_arg(family_id, "family")), "family")
    if not campus.sees_family(membership, family.id):
        raise NotFound("That family was not found.")
    return family


class StoreFamiliesView(StoreView):
    """GET the families that have bought from the store on account: what each owes, its store credit and its store account."""

    def get(self, request, school_id):
        membership = acting_membership(request, school_id)
        limit, offset = paging(request)
        owing_only = request.query_params.get("owing") in ("1", "true")
        ids = set(StoreCharge.objects.filter(school=membership.school).values_list("family_id", flat=True))
        ids |= set(StoreCreditEntry.objects.filter(school=membership.school).values_list("family_id", flat=True))
        on_campus = campus.family_ids(membership)  # only the campus's families, for someone limited to one
        if on_campus is not None:
            ids = {family_id for family_id in ids if str(family_id) in on_campus}
        rows = []
        for family in Family.objects.filter(school=membership.school, id__in=ids).order_by("display_name", "id"):
            now = ledger.position(family)
            if owing_only and not now.outstanding_minor:
                continue
            rows.append({"family": {"id": str(family.id), "code": family.code, "name": family.display_name}, **ledger.statement(family, staff=True, limit=10)})
        rows.sort(key=lambda r: (-r["outstandingMinor"], r["family"]["name"]))
        open_total = StoreCharge.objects.filter(school=membership.school, status=ChargeStatus.OPEN, family_id__in=ids).aggregate(total=Sum("amount_minor"))["total"] or 0
        return Response({
            "families": rows[offset:offset + limit], "count": len(rows),
            "owedMinor": sum(r["outstandingMinor"] for r in rows), "openChargesMinor": open_total,
            "hasProvider": accounts.active_connection(membership.school) is not None,
        })


class StoreFamilyView(StoreView):
    """GET one family's store statement, for the Finance Office."""

    def get(self, request, school_id, family_id):
        membership = acting_membership(request, school_id)
        family = _family(membership, family_id)
        return Response({"family": {"id": str(family.id), "code": family.code, "name": family.display_name}, **ledger.statement(family, staff=True)})


class StoreCounterPaymentView(StoreView):
    """POST a payment taken at the counter for something bought on account: {amount (naira), method, reference}."""

    def post(self, request, school_id, charge_id):
        membership = acting_membership(request, school_id)
        data = body(request)
        settlement = ledger.record_counter_payment(
            membership, uuid_arg(charge_id, "sale"), amount_naira=data.get("amount"), method=data.get("method"), reference=data.get("reference", ""),
        )
        return Response({"family": str(settlement.family_id), **ledger.statement(settlement.family, staff=True)}, status=201)


class StoreRefundView(StoreView):
    """POST a refund of a family's store credit: {amount (naira), method, reference, reason}."""

    def post(self, request, school_id, family_id):
        membership = acting_membership(request, school_id)
        data = body(request)
        entry = ledger.refund_credit(
            membership, uuid_arg(family_id, "family"), amount_naira=data.get("amount"), method=data.get("method"),
            reference=data.get("reference", ""), reason=data.get("reason", ""),
        )
        return Response(ledger.statement(entry.family, staff=True), status=201)


class StoreAccountRetryView(StoreView):
    """POST to ask the school's provider again for a family's store account."""

    def post(self, request, school_id, family_id):
        membership = acting_membership(request, school_id)
        request_row = accounts.try_again(membership, uuid_arg(family_id, "family"))
        return Response(ledger.statement(request_row.family, staff=True), status=202)


class StoreOrdersView(StoreView):
    """GET the orders parents placed in the app. ?state= open (default: not yet collected, oldest first), ready, awaiting_payment,
    collected, cancelled or all. Also says how many of each item are held for orders, and whether parents can order."""

    def get(self, request, school_id):
        membership = acting_membership(request, school_id)
        limit, offset = paging(request)
        return Response(orders.staff_list(
            membership.school, state=request.query_params.get("state") or "open", limit=limit, offset=offset,
            families=campus.family_ids(membership),
        ))


class StoreOrderHandOverView(StoreView):
    """POST: the family collects a paid order. Refused until it is fully paid."""

    def post(self, request, school_id, order_id):
        membership = acting_membership(request, school_id)
        order = orders.hand_over(membership, uuid_arg(order_id, "order"))
        return Response({"order": orders.rows([order], staff=True)[0]})


class StoreOrderCancelView(StoreView):
    """POST {reason}: cancel an order not yet collected. Its items go back on the shelf; anything paid becomes store credit."""

    def post(self, request, school_id, order_id):
        membership = acting_membership(request, school_id)
        order = orders.cancel_by_school(membership, uuid_arg(order_id, "order"), reason=body(request).get("reason", ""))
        return Response({"order": orders.rows([order], staff=True)[0]})


class StoreSettingsView(StoreView):
    """GET / PUT {parentsCanOrder}: whether parents can order from the store in the app."""

    def get(self, request, school_id):
        membership = acting_membership(request, school_id)
        return Response(self._body(membership.school))

    def put(self, request, school_id):
        membership = acting_membership(request, school_id)
        if campus.scope(membership) is not None:
            raise StoreRefused("The store is the whole school's, so only someone who looks after the whole school changes this.", "whole_school_only")
        orders.set_parents_can_order(membership, body(request).get("parentsCanOrder"))
        return Response(self._body(membership.school))

    @staticmethod
    def _body(school) -> dict:
        return {
            "parentsCanOrder": orders.settings_for(school).parents_can_order, "closedReason": orders.closed_reason(school),
            "hasProvider": accounts.active_connection(school) is not None,
        }
