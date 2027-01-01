from django.contrib import admin
from django.urls import include, path

from apps.accounts.web import delete_account_page
from apps.leads.web import demo_request

urlpatterns = [
    path("admin/", admin.site.urls),
    path("console/", include("apps.console.urls")),
    # SkulGen Print's partner printers sign in here (apps/console/printer_views.py): not the console, not a school.
    path("printer/", include("apps.console.printer_urls")),
    path("api/v1/", include("config.api_v1")),
    path("iclock/", include("apps.terminals.urls")),
    path("", include("apps.domains.urls")),
    path("invite/", include("apps.invitations.web_urls")),
    # Staff registering themselves from a link the school shared (apps.invitations.join_web).
    path("join/", include("apps.invitations.join_urls")),
    path("verify/", include("apps.designs.web_urls")),
    # The button and "stop SkulGen news" links in campaign emails (apps.announcements.web).
    path("m/", include("apps.announcements.web_urls")),
    path("account/delete/", delete_account_page),
    # The "Request a demo" form on skulgen.com (apps.leads.web).
    path("demo-request/", demo_request, name="demo_request"),
]
