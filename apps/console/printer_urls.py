"""The partner printer's portal (printer_views.py), at /printer/ on the console's host."""

from django.urls import path

from . import printer_views

app_name = "printer"

urlpatterns = [
    path("", printer_views.printer_home, name="home"),
    path("login/", printer_views.PrinterLoginView.as_view(), name="login"),
    path("logout/", printer_views.printer_logout, name="logout"),
    path("password/", printer_views.PrinterPasswordView.as_view(), name="password"),
    path("jobs/<uuid:job_id>/", printer_views.printer_job, name="job"),
    path("files/<str:token>/", printer_views.printer_file, name="file"),
]
