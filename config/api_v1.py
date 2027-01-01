"""Every /api/v1/ route, one line per feature.

A feature owns its own urls.py. To add a feature, add its line here.
"""

from django.urls import include, path

urlpatterns = [
    path("", include("apps.core.urls")),
    path("auth/", include("apps.accounts.urls")),
    path("", include("apps.credentials.urls")),
    path("", include("apps.organizations.urls")),
    path("", include("apps.billing.urls")),
    path("", include("apps.schools.urls")),
    path("", include("apps.students.urls")),
    path("", include("apps.notifications.urls")),
    path("", include("apps.announcements.urls")),
    path("", include("apps.access.urls")),
    path("sync/", include("apps.sync.urls")),
    path("owner/", include("apps.owner.urls")),
    path("staff/", include("apps.staff.urls")),
    path("alumni/", include("apps.alumni.urls")),
    path("", include("apps.invitations.urls")),
    path("dashboards/", include("apps.dashboards.urls")),
    path("", include("apps.transferverify.urls")),
    path("", include("apps.bankconnect.urls")),
    path("", include("apps.receivables.urls")),
    path("", include("apps.schoolstore.urls")),
    path("", include("apps.smartcollect.urls")),
    path("", include("apps.mandates.urls")),
    path("", include("apps.media.urls")),
    path("", include("apps.releases.urls")),
    path("", include("apps.promotions.urls")),
    path("", include("apps.fingerprints.urls")),
    path("", include("apps.designs.urls")),
    path("", include("apps.printing.urls")),
    path("", include("apps.papers.urls")),
    path("", include("apps.lesson_delivery.urls")),
    path("", include("apps.class_register.urls")),
]
