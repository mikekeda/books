"""Models for the accounts app."""

from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """
    A person with their own library.

    Same as Django's user for now. It exists because the user model can't easily be replaced once there is
    data, and signing in with Apple may need extra fields later.
    """
