from django.urls import path

from . import views

urlpatterns = [
    path("cdata", views.cdata),
    path("cdata.aspx", views.cdata),
    path("<path:what>", views.anything_else),
]
