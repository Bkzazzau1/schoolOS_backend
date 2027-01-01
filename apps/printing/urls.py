from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/printing/"

urlpatterns = [
    path(f"{_BASE}products/", views.ProductsView.as_view()),
    path(f"{_BASE}packages/", views.PackagesView.as_view()),
    path(f"{_BASE}sheets/suggestion/", views.SheetSuggestionView.as_view()),
    path(f"{_BASE}orders/", views.OrdersView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/", views.OrderView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/files/<uuid:file_id>/", views.OrderFileView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/pay/", views.OrderPayView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/payments/<uuid:payment_id>/check/", views.PaymentCheckView.as_view()),
    path(f"{_BASE}orders/<uuid:order_id>/<slug:action>/", views.OrderActionView.as_view()),
]
