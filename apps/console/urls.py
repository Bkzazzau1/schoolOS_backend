from django.urls import path

from . import union_views, views

app_name = "console"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("organizations/", views.organization_list, name="organizations"),
    path("organizations/<uuid:organization_id>/", views.organization_detail, name="organization_detail"),
    path("pricing/", views.pricing_overview, name="pricing"),
    path("schools/<uuid:school_id>/enterprise/", views.school_enterprise_agreement, name="school_enterprise_agreement"),
    path("schools/<uuid:school_id>/discount/", views.school_discount, name="school_discount"),
    path("census/", views.census_exceptions, name="census_exceptions"),
    path("duplicate-payments/", views.duplicate_payments, name="duplicate_payments"),
    path("announcements/", views.announcements, name="announcements"),
    # SkulGen's own staff: which proprietors' unions exist and who administers each.
    path("unions/", union_views.unions, name="unions"),
    # The union's own administrator - not SkulGen staff, and nothing above is open to them.
    path("union/login/", union_views.UnionLoginView.as_view(), name="union_login"),
    path("union/logout/", union_views.union_logout, name="union_logout"),
    path("union/password/", union_views.UnionPasswordChangeView.as_view(), name="union_password"),
    path("union/", union_views.union_home, name="union_home"),
    path("union/<uuid:association_id>/", union_views.union_detail, name="union_detail"),
]
