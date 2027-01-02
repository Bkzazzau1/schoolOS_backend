from django.urls import path
from django.views.generic import RedirectView

from . import (
    growth_views, lead_views, marketing_views, package_views, print_package_views, print_views, promo_views,
    release_views, school_views, terminal_views, union_views, views,
)

app_name = "console"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("organizations/", views.organization_list, name="organizations"),
    path("organizations/<uuid:organization_id>/", views.organization_detail, name="organization_detail"),
    path("schools/", school_views.school_list, name="schools"),
    path("schools/<uuid:school_id>/", school_views.school_detail, name="school_detail"),
    path("pricing/", package_views.packages_page, name="pricing"),
    path("pricing/brochure/", package_views.brochure, name="brochure"),
    path("schools/<uuid:school_id>/enterprise/", views.school_enterprise_agreement, name="school_enterprise_agreement"),
    path("schools/<uuid:school_id>/discount/", views.school_discount, name="school_discount"),
    path("census/", views.census_exceptions, name="census_exceptions"),
    path("duplicate-payments/", views.duplicate_payments, name="duplicate_payments"),
    # Campaigns took over from the pop-up-only announcements page; old links still land.
    path("announcements/", RedirectView.as_view(pattern_name="console:marketing"), name="announcements"),
    path("marketing/", marketing_views.campaigns, name="marketing"),
    path("marketing/campaigns/new/", marketing_views.campaign_edit, name="campaign_new"),
    path("marketing/campaigns/<uuid:campaign_id>/", marketing_views.campaign_detail, name="campaign_detail"),
    path("marketing/campaigns/<uuid:campaign_id>/edit/", marketing_views.campaign_edit, name="campaign_edit"),
    path("marketing/leads/", lead_views.leads, name="leads"),
    path("marketing/leads/new/", lead_views.lead_edit, name="lead_new"),
    path("marketing/leads/import/", lead_views.lead_import, name="lead_import"),
    path("marketing/leads/<uuid:lead_id>/", lead_views.lead_detail, name="lead_detail"),
    path("marketing/leads/<uuid:lead_id>/edit/", lead_views.lead_edit, name="lead_edit"),
    path("marketing/promo-codes/", promo_views.promo_codes, name="promo_codes"),
    path("marketing/promo-codes/new/", promo_views.promo_edit, name="promo_new"),
    path("marketing/promo-codes/<uuid:promo_id>/", promo_views.promo_detail, name="promo_detail"),
    path("marketing/promo-codes/<uuid:promo_id>/edit/", promo_views.promo_edit, name="promo_edit"),
    path("marketing/referrals/", promo_views.referrals, name="referrals"),
    path("marketing/growth/", growth_views.growth, name="growth"),
    path("terminals/", terminal_views.terminals, name="terminals"),
    # SkulGen Print (apps/printing): the order board, one order, and the partner printers.
    path("print/", print_views.print_board, name="print_board"),
    path("print/orders/<uuid:order_id>/", print_views.print_order, name="print_order"),
    path("print/payments/<uuid:payment_id>/proof/", print_views.print_proof, name="print_proof"),
    path("print/jobs/<uuid:job_id>/photo/", print_views.print_photo, name="print_photo"),
    path("print/problems/<uuid:dispute_id>/photo/", print_views.print_problem_photo, name="print_problem_photo"),
    path("print/files/<uuid:file_id>/", print_views.print_file, name="print_file"),
    path("print/printers/", print_views.printers, name="printers"),
    path("print/packages/", print_package_views.print_packages, name="print_packages"),
    path("print/packages/<uuid:school_id>/", print_package_views.print_school_packages, name="print_school_packages"),
    path("releases/", release_views.releases, name="releases"),
    # SkulGen's own staff: which proprietors' unions exist and who administers each.
    path("unions/", union_views.unions, name="unions"),
    # The union's own administrator - not SkulGen staff, and nothing above is open to them.
    path("union/login/", union_views.UnionLoginView.as_view(), name="union_login"),
    path("union/logout/", union_views.union_logout, name="union_logout"),
    path("union/password/", union_views.UnionPasswordChangeView.as_view(), name="union_password"),
    path("union/", union_views.union_home, name="union_home"),
    # Open to anyone with the link: a proprietor applying to join a chapter.
    path("union/join/<uuid:association_id>/", union_views.union_join, name="union_join"),
    path("union/<uuid:association_id>/", union_views.union_detail, name="union_detail"),
    path("union/<uuid:association_id>/members/", union_views.union_members, name="union_members"),
    path("union/<uuid:association_id>/meetings/", union_views.union_meetings, name="union_meetings"),
    path("union/<uuid:association_id>/notices/", union_views.union_notices, name="union_notices"),
    path("union/<uuid:association_id>/chapters/", union_views.union_chapters, name="union_chapters"),
]
