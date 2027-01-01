from django.urls import path

from .join_web import code_page, join_page

urlpatterns = [
    path("<str:token>/", join_page),
    path("<str:token>/code/", code_page),
]
