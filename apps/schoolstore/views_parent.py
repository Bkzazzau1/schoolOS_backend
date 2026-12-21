"""A parent ordering from the school store in the app: the store's items, their own children, their family's orders and the store
account to pay into. A parent is found through the guardian records linked to their signed-in account, never through anything the app
claims (see orders.py)."""

from rest_framework.response import Response

from apps.receivables.http import body, uuid_arg
from apps.receivables.views_parent import _parent

from . import orders
from .views import StoreView


class ShopView(StoreView):
    """GET what the parent can order, for which child, and their family's orders."""

    def get(self, request, school_id):
        return Response(orders.shop(_parent(request, school_id)))


class ShopOrdersView(StoreView):
    """POST {studentId, items: [{itemId, quantity}], note, requestId}: place an order. The family's store account is charged now and the
    items are held; the school hands them over once it is paid. Answers with the order and the parent's refreshed store."""

    def post(self, request, school_id):
        parent = _parent(request, school_id)
        data = body(request)
        order = orders.place(
            parent, student_code=data.get("studentId"), items=data.get("items"), note=data.get("note", ""), request_id=data.get("requestId", ""),
        )
        return Response({"order": orders.rows([order], staff=False)[0], **orders.shop(parent)}, status=201)


class ShopOrderCancelView(StoreView):
    """POST: cancel the family's order while nothing has been paid towards it."""

    def post(self, request, school_id, order_id):
        parent = _parent(request, school_id)
        order = orders.cancel_by_parent(parent, uuid_arg(order_id, "order"))
        return Response({"order": orders.rows([order], staff=False)[0], **orders.shop(parent)})
