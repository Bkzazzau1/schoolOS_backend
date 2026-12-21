"""The Finance Office's view of what families owe the school store: who owes what, their store account numbers, payments taken at the
counter for things bought on account, refunds of store credit, and asking again for a store account the provider did not make."""

from django.db.models import Sum
from rest_framework.response import Response

from apps.receivables.http import ReceivablesView, body, found, paging, uuid_arg
from apps.receivables.models import Family
from apps.receivables.permissions import acting_membership

from . import accounts, ledger
from .ledger import StoreRefused
from .models import ChargeStatus, StoreCharge, StoreCreditEntry


class StoreView(ReceivablesView):
    def handle_exception(self, exc):
        if isinstance(exc, StoreRefused):
            return Response({"code": exc.code, "message": exc.message}, status=400)
        return super().handle_exception(exc)


def _family(membership, family_id) -> Family:
    return found(Family.objects.filter(school=membership.school, id=uuid_arg(family_id, "family")), "family")


class StoreFamiliesView(StoreView):
    """GET the families that have bought from the store on account: what each owes, its store credit and its store account."""

    def get(self, request, school_id):
        membership = acting_membership(request, school_id)
        limit, offset = paging(request)
        owing_only = request.query_params.get("owing") in ("1", "true")
        ids = set(StoreCharge.objects.filter(school=membership.school).values_list("family_id", flat=True))
        ids |= set(StoreCreditEntry.objects.filter(school=membership.school).values_list("family_id", flat=True))
        rows = []
        for family in Family.objects.filter(school=membership.school, id__in=ids).order_by("display_name", "id"):
            now = ledger.position(family)
            if owing_only and not now.outstanding_minor:
                continue
            rows.append({"family": {"id": str(family.id), "code": family.code, "name": family.display_name}, **ledger.statement(family, staff=True, limit=10)})
        rows.sort(key=lambda r: (-r["outstandingMinor"], r["family"]["name"]))
        open_total = StoreCharge.objects.filter(school=membership.school, status=ChargeStatus.OPEN).aggregate(total=Sum("amount_minor"))["total"] or 0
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
