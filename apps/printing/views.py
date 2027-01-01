"""SkulGen Print order endpoints (docs/contracts/print-orders.md). Everything from here on needs a connection:
orders are not synced records.

- GET  schools/<id>/printing/products/                 what can be ordered, its choices and the school's prices
- GET  schools/<id>/printing/packages/                 the school's packages, the latest term first: what each
                                                       includes, what its orders used and what is left
- GET  schools/<id>/printing/sheets/suggestion/?termId=&classIds=a,b&sheetsEach=   how many exam sheets to order
- GET  schools/<id>/printing/orders/                   the school's orders, newest first
- POST schools/<id>/printing/orders/                   a new draft {requestId, product, termId, classIds, options?, rush?, note?}
                                                       (exam sheets: {requestId, product, sheetKind, quantity?, section?,
                                                       subject?, termId?, classIds?, perSubject?, copies?, ...})
- GET  schools/<id>/printing/orders/<order>/           one order, with its pupils, price, files and history
- POST schools/<id>/printing/orders/<order>/change/    {classIds?, options?, rush?, note?}  (a draft)
- POST schools/<id>/printing/orders/<order>/check/     check the pupils again (a draft)
- POST schools/<id>/printing/orders/<order>/leave-out/ {studentId, reason}
- POST schools/<id>/printing/orders/<order>/include/   {studentId}
- POST schools/<id>/printing/orders/<order>/submit/    send for approval: the files are made in the background
- POST schools/<id>/printing/orders/<order>/return/    {reason?}  back to draft, to change it
- POST schools/<id>/printing/orders/<order>/approve/   {expectedTotalMinor}  the price the person saw
- POST schools/<id>/printing/orders/<order>/withdraw-approval/  {reason?}  take back an approval nothing was paid on
- POST schools/<id>/printing/orders/<order>/cancel/    {reason}
- GET  schools/<id>/printing/orders/<order>/files/<file>/   one of the files, as a PDF
- POST schools/<id>/printing/orders/<order>/pay/       {method, part?, proofAssetId?, note?}  start paying
- POST schools/<id>/printing/orders/<order>/payments/<payment>/check/   ask Paystack whether it was paid
- POST schools/<id>/printing/orders/<order>/confirm-delivery/  {note?}  it arrived
- POST schools/<id>/printing/orders/<order>/report-problem/    {kind, description, photoAssetId?}  something was wrong
- POST schools/<id>/printing/orders/<order>/reprint/   {requestId, studentIds | quantity, note?}  reprint what the
                                                       school got wrong (a new draft, at the normal price)

Refusals are 422 {"code", "message"}: "rejected", or "not_ready", "no_price", "files_out_of_date", "price_changed",
and for payments "not_payable", "placeholder_price", "paid", "awaiting_check", "deposit_paid", "online_unavailable",
"transfer_unavailable", "no_email", "proof_not_ready", "paystack_error".
"""

from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Rejected
from apps.media.storage import get_storage
from apps.media.storage.base import MediaStorageError

from . import access, delivery, packages, payments, reprints, serializers, services, sheet_orders
from .models import PrintFile, PrintOrder, PrintProduct

_MAX_FILE_BYTES = 25 * 1024 * 1024


def _refused(error: Rejected) -> Response:
    return Response({"code": getattr(error, "code", "rejected"), "message": error.message},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)


def _not_found() -> Response:
    return Response({"code": "not_found", "message": "There is no such order here."}, status=status.HTTP_404_NOT_FOUND)


def _order(membership, order_id) -> PrintOrder | None:
    """The order, if this person may see it at all (access.sees_order); None looks the same as no such order."""
    try:
        order = PrintOrder.objects.select_related("product").filter(school=membership.school, id=order_id).first()
    except ValueError:
        return None
    return order if order is not None and access.sees_order(membership, order) else None


class ProductsView(APIView):
    def get(self, request, school_id):
        access.require(request, school_id)
        return Response({"products": [serializers.product_json(p) for p in PrintProduct.objects.filter(is_active=True)]})


class PackagesView(APIView):
    """The school's SkulGen Print packages (print.md 6, step 11). SkulGen staff give them; the app only shows them,
    and never a package's price."""

    def get(self, request, school_id):
        membership = access.require(request, school_id)
        return Response({"packages": [packages.summary(found) for found in packages.of_school(membership.school)]})


class SheetSuggestionView(APIView):
    """How many exam sheets to order for some classes: pupils x subjects x sheets each, and a spare. Only for whoever
    prepares orders, and only for classes they may order for."""

    def get(self, request, school_id):
        membership = access.require(request, school_id)
        if not access.may_prepare(membership):
            return Response({"code": "forbidden", "message": "You may follow this school's print orders, but not "
                                                             "prepare them."}, status=status.HTTP_403_FORBIDDEN)
        params = request.query_params
        chosen = [value.strip() for value in params.get("classIds", "").split(",") if value.strip()]
        try:
            sheets_each = int(params.get("sheetsEach") or 1)
        except ValueError:
            sheets_each = 0
        try:
            found = sheet_orders.suggestion(membership, params.get("termId", ""),
                                            sheet_orders.class_ids({"classIds": chosen}), sheets_each)
        except Rejected as error:
            return _refused(error)
        return Response(found)


class OrdersView(APIView):
    def get(self, request, school_id):
        membership = access.require(request, school_id)
        orders = PrintOrder.objects.filter(school=membership.school).select_related("product", "package__package")[:200]
        return Response({"orders": [serializers.summary(o) for o in orders if access.sees_order(membership, o)]})

    def post(self, request, school_id):
        membership = access.require(request, school_id)
        try:
            order, created = services.create(membership, request.data if isinstance(request.data, dict) else {})
        except Rejected as error:
            return _refused(error)
        return Response(serializers.detail(order, membership), status=201 if created else 200)


class OrderView(APIView):
    def get(self, request, school_id, order_id):
        membership = access.require(request, school_id)
        order = _order(membership, order_id)
        if order is None:
            return _not_found()
        return Response(serializers.detail(order, membership))


_ACTIONS = {
    "change": services.change,
    "check": lambda membership, order_id, body: services.check(membership, order_id),
    "leave-out": services.leave_out,
    "include": services.include,
    "submit": lambda membership, order_id, body: services.submit(membership, order_id),
    "return": services.return_to_draft,
    "approve": services.approve,
    "withdraw-approval": payments.withdraw_approval,
    "cancel": services.cancel,
    "confirm-delivery": delivery.confirm_delivery,
    "report-problem": delivery.report_problem,
    # The answer is the new draft, not the order it reprints.
    "reprint": reprints.school_reprint,
}


class OrderActionView(APIView):
    def post(self, request, school_id, order_id, action):
        membership = access.require(request, school_id)
        run = _ACTIONS.get(action)
        if run is None or _order(membership, order_id) is None:
            return _not_found()
        body = request.data if isinstance(request.data, dict) else {}
        try:
            order = run(membership, order_id, body)
        except Rejected as error:
            return _refused(error)
        return Response(serializers.detail(order, membership))


class OrderPayView(APIView):
    """Start paying. The answer is the order, with the payment just started as "startedPayment" (its Paystack
    checkout to open, or the transfer waiting for SkulGen to check it)."""

    def post(self, request, school_id, order_id):
        membership = access.require(request, school_id)
        if _order(membership, order_id) is None:
            return _not_found()
        body = request.data if isinstance(request.data, dict) else {}
        try:
            order, payment = payments.pay(membership, order_id, body)
        except Rejected as error:
            return _refused(error)
        return Response({**serializers.detail(order, membership), "startedPayment": serializers.payment_json(payment)},
                        status=status.HTTP_201_CREATED)


class PaymentCheckView(APIView):
    def post(self, request, school_id, order_id, payment_id):
        membership = access.require(request, school_id)
        if _order(membership, order_id) is None:
            return _not_found()
        try:
            order = payments.check(membership, order_id, payment_id)
        except Rejected as error:
            return _refused(error)
        return Response(serializers.detail(order, membership))


class OrderFileView(APIView):
    def get(self, request, school_id, order_id, file_id):
        membership = access.require(request, school_id)
        order = _order(membership, order_id) if access.may_see_contents(membership) else None
        found = PrintFile.objects.select_related("asset").filter(order=order, id=file_id).first() if order else None
        if found is None:
            return Response({"code": "not_found", "message": "There is no such file here."}, status=404)
        try:
            data = get_storage().read_bytes(found.asset.storage_key, max_bytes=_MAX_FILE_BYTES)
        except MediaStorageError:
            return Response({"code": "storage_error", "message": "The file could not be read just now. Try again shortly."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        response = HttpResponse(data, content_type="application/pdf")
        part = f" part {found.part} of {found.parts}" if found.parts > 1 else ""
        name = "".join(c if c.isalnum() or c in " ._-" else " " for c in f"{order.reference} {found.class_name}{part}")
        response["Content-Disposition"] = f'inline; filename="{" ".join(name.split())[:120] or "print-file"}.pdf"'
        response["Cache-Control"] = "private, no-store"
        return response
