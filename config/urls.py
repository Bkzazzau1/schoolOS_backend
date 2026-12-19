from django.contrib import admin
from django.urls import include, path

from apps.accounts.web import delete_account_page

urlpatterns = [
    path("admin/", admin.site.urls),
    path("console/", include("apps.console.urls")),
    path("api/v1/", include("config.api_v1")),
    path("iclock/", include("apps.terminals.urls")),
    path("", include("apps.domains.urls")),
    path("invite/", include("apps.invitations.web_urls")),
    # The button and "stop SkulGen news" links in campaign emails (apps.announcements.web).
    path("m/", include("apps.announcements.web_urls")),
    path("account/delete/", delete_account_page),
]
