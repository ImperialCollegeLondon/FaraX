"""URL configuration for the FaraX project.

`urlpatterns` maps URL paths to views. See
https://docs.djangoproject.com/en/6.1/topics/http/urls/.
"""

from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path
from django.views.generic import TemplateView

urlpatterns = [
    path(
        "",
        login_required(TemplateView.as_view(template_name="home.html")),
        name="home",
    ),
    path("accounts/login/", LoginView.as_view(), name="login"),
    path(
        "accounts/logout/",
        LogoutView.as_view(template_name="registration/logout.html"),
        name="logout",
    ),
    path("admin/", admin.site.urls),
]
