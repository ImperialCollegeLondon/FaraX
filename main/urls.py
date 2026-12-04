"""URL configuration for the main app."""

from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path
from django.views.generic import TemplateView

from .views import PasswordChangeView

urlpatterns = [
    path(
        "",
        login_required(TemplateView.as_view(template_name="main/home.html")),
        name="home",
    ),
    path(
        "accounts/login/",
        LoginView.as_view(template_name="main/login.html"),
        name="login",
    ),
    path(
        "accounts/logout/",
        LogoutView.as_view(template_name="main/logout.html"),
        name="logout",
    ),
    path(
        "accounts/password_change/",
        PasswordChangeView.as_view(),
        name="password_change",
    ),
]
