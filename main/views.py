"""Views for the main app."""

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordChangeForm
from django.http import HttpResponse
from django.urls import reverse_lazy


class PasswordChangeView(auth_views.PasswordChangeView):
    """Change the signed-in user's password, then return home with a message."""

    template_name = "main/password_change.html"
    success_url = reverse_lazy("home")

    def form_valid(self, form: PasswordChangeForm) -> HttpResponse:
        """Save the new password and confirm the change to the user."""
        response = super().form_valid(form)
        messages.success(self.request, "Your password has been changed.")
        return response
