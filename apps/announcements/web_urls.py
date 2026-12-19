from django.urls import path

from . import web

urlpatterns = [
    path("c/<uuid:delivery_id>/", web.click),
    path("u/<uuid:delivery_id>/", web.unsubscribe),
]
