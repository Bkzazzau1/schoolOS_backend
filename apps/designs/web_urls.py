from django.urls import path

from . import web

urlpatterns = [
    path("<str:token>/", web.verify, name="document_check"),
]
