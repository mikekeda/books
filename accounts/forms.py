"""Forms for the accounts app."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UsernameField
from django.core.cache import cache

from accounts.models import User

LINKS_A_DAY = 5


class LoginForm(AuthenticationForm):
    """Django's own, except that the username is an email address for everyone who signed up."""

    username = UsernameField(
        label="Email or username", widget=forms.TextInput(attrs={"autofocus": True, "inputmode": "email"})
    )
    error_messages = {**AuthenticationForm.error_messages, "invalid_login": "Wrong email or password."}

    def clean_username(self) -> str:
        """Signing up stores the address in lower case."""
        username = self.cleaned_data["username"]
        return username.lower() if "@" in username else username


class LinkForm(PasswordResetForm):
    """Django's own, with a limit against flooding somebody else's mailbox."""

    def clean_email(self) -> str:
        """Unknown addresses count too, so the page doesn't tell who has an account."""
        email = self.cleaned_data["email"].lower()
        key = email.casefold()  # As Django compares addresses.
        cache.add(key, 0, timeout=24 * 60 * 60)
        if cache.incr(key) > LINKS_A_DAY:
            raise forms.ValidationError(
                "No more links for this address today. Look in the spam folder, or try again tomorrow."
            )
        return email


class SignUpForm(LinkForm):
    """
    Create an account if there is none for this address, and send the link to choose a password.

    Opening the link proves that the address is right. Until then there is no password, so nobody can log in.
    """

    email = forms.EmailField(max_length=150, widget=forms.EmailInput(attrs={"autocomplete": "email"}))

    def save(self, **kwargs):
        """The same answer and email for a known address, so the page doesn't tell who has an account."""
        email = self.cleaned_data["email"]
        if not User.objects.filter(email__iexact=email).exists():
            User.objects.get_or_create(username=email, defaults={"email": email})
        super().save(**kwargs)
