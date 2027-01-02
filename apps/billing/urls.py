from django.urls import path

from .plan_views import SchoolPlanCheckView, SchoolPlanPayView, SchoolPlanView
from .public_views import PublicPackagesView
from .views import (
    InvoiceCheckoutView,
    OrganizationInvoiceListView,
    OrganizationSubscriptionView,
    PaymentVerifyView,
    PaystackWebhookView,
    PlanListView,
    SchoolEntitlementView,
)

urlpatterns = [
    path("plans/", PlanListView.as_view()),
    path(
        "organizations/<uuid:organization_id>/subscription/",
        OrganizationSubscriptionView.as_view(),
    ),
    path(
        "schools/<uuid:school_id>/billing/entitlements/",
        SchoolEntitlementView.as_view(),
    ),
    path(
        "organizations/<uuid:organization_id>/billing/invoices/",
        OrganizationInvoiceListView.as_view(),
    ),
    path(
        "organizations/<uuid:organization_id>/billing/invoices/<uuid:invoice_id>/checkout/",
        InvoiceCheckoutView.as_view(),
    ),
    path(
        "organizations/<uuid:organization_id>/billing/payments/<str:reference>/verify/",
        PaymentVerifyView.as_view(),
    ),
    path("billing/webhooks/paystack/", PaystackWebhookView.as_view()),
    path("schools/<uuid:school_id>/plan/", SchoolPlanView.as_view()),
    path("schools/<uuid:school_id>/plan/pay/", SchoolPlanPayView.as_view()),
    path("schools/<uuid:school_id>/plan/check/", SchoolPlanCheckView.as_view()),
    path("public/packages/", PublicPackagesView.as_view()),
]
