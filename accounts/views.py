"""Views for the accounts app."""

from django.contrib.auth.views import PasswordChangeView
from django.contrib.messages.views import SuccessMessageMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse_lazy
from django.views.decorators.http import require_GET


@require_GET
def account(request: HttpRequest) -> HttpResponse:
    """Who is logged in, with the way to the password and out."""
    return render(request, "accounts/account.html")


class ChangePassword(SuccessMessageMixin, PasswordChangeView):
    """Django's own password change, but it says that it worked."""

    template_name = "accounts/password.html"
    success_url = reverse_lazy("account")
    success_message = "Password changed."
