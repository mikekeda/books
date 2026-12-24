"""Tests for signing up, logging in and forgotten passwords."""

import re

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from accounts.models import User

PASSWORD = "quiet-Lamp-93"


class SignUpTest(TestCase):
    """Anybody with an email address can create an account."""

    def ask(self, page, email):
        """Send the form that asks for a link."""
        self.assertRedirects(self.client.post(reverse(page), {"email": email}), reverse("password_reset_done"))

    def open_link(self):
        """Open the link in the newest email."""
        return self.client.get(re.search(r"http://testserver(\S+)", mail.outbox[-1].body)[1], follow=True)

    def test_sign_up(self):
        """The account works after opening the link, once. Later the email address is the login."""
        self.ask("signup", "Ann@Example.com")
        self.assertFalse(self.client.login(username="ann@example.com", password=""))
        self.assertEqual(self.client.get(reverse("account")).status_code, 302)
        address = self.open_link().request["PATH_INFO"]
        response = self.client.post(address, {"new_password1": PASSWORD, "new_password2": PASSWORD}, follow=True)
        self.assertContains(response, "No books yet")
        user = User.objects.get()
        self.assertEqual((user.username, user.email, user.is_staff), ("ann@example.com", "ann@example.com", False))

        self.client.logout()
        self.assertContains(self.open_link(), "used already")
        response = self.client.post(
            reverse("login"), {"username": "Ann@example.com", "password": PASSWORD}, follow=True
        )
        self.assertContains(response, "No books yet")

    def test_known_address(self):
        """Signing up again neither changes the account nor tells that there is one. It just sends a link."""
        user = User.objects.create_user("mike", "mike@example.com", PASSWORD)
        self.ask("signup", "Mike@example.com")
        self.assertEqual((User.objects.get(), mail.outbox[0].to), (user, ["mike@example.com"]))
        self.assertTrue(User.objects.get().check_password(PASSWORD))

    def test_forgotten_password(self):
        """Only known addresses get a link, and the page doesn't tell which ones those are."""
        User.objects.create_user("mike", "mike@example.com", PASSWORD)
        for email, count in (("nobody@example.com", 0), ("mike@example.com", 1)):
            self.ask("forgot", email)
            self.assertEqual((len(mail.outbox), User.objects.count()), (count, 1))
        self.assertContains(self.open_link(), "Choose a password")
