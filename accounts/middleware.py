"""Middleware for the accounts app."""

from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect


class LoginRequired(LoginRequiredMiddleware):
    """
    Django's own, except that after logging in nobody lands on an address that only accepts forms.

    That happened with a page that was still open on the phone after the password was changed on the computer: a tap
    on "Remove" led to the login and then to an empty error page.
    """

    def handle_no_permission(self, request: HttpRequest, view_func) -> HttpResponse:
        """Send the user to the login page, and back to this address only if it is a page."""
        if request.method != "GET":
            return redirect("login")
        return super().handle_no_permission(request, view_func)
