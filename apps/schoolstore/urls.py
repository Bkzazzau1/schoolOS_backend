from django.urls import path

from . import views

_BASE = "schools/<uuid:school_id>/store/"

urlpatterns = [
    path(f"{_BASE}families/", views.StoreFamiliesView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/", views.StoreFamilyView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/refunds/", views.StoreRefundView.as_view()),
    path(f"{_BASE}families/<uuid:family_id>/account/", views.StoreAccountRetryView.as_view()),
    path(f"{_BASE}charges/<uuid:charge_id>/payments/", views.StoreCounterPaymentView.as_view()),
]
