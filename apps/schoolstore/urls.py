from django.urls import path

from . import views, views_parent

_BASE = "schools/<uuid:school_id>/store/"

urlpatterns = [
    path(f"{_BASE}families/", views.StoreFamiliesView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/", views.StoreFamilyView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/refunds/", views.StoreRefundView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/account/", views.StoreAccountRetryView.as_view()),
    path(f"{_BASE}charges/<uuid:charge_id>/payments/", views.StoreCounterPaymentView.as_view()),
    # Parents' orders, for the Finance Office.
    path(f"{_BASE}settings/", views.StoreSettingsView.as_view()),
    path(f"{_BASE}orders/", views.StoreOrdersView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/hand-over/", views.StoreOrderHandOverView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/cancel/", views.StoreOrderCancelView.as_view()),
    # A parent ordering in the app.
    path(f"{_BASE}shop/", views_parent.ShopView.as_view()),
    path(f"{_BASE}shop/orders/", views_parent.ShopOrdersView.as_view()),
    path(f"{_BASE}shop/orders/<uuid:order_id>/cancel/", views_parent.ShopOrderCancelView.as_view()),
]
