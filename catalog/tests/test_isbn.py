"""Tests for ISBN parsing."""

from django.test import SimpleTestCase

from catalog.isbn import normalize_isbn


class NormalizeIsbnTest(SimpleTestCase):
    """normalize_isbn accepts what people scan or type and rejects everything else."""

    def test_valid(self):
        """ISBN-13 and ISBN-10 are accepted with or without separators."""
        for raw, expected in (
            ("9780132350884", "9780132350884"),
            ("978-0-13-235088-4", "9780132350884"),
            (" 978\u20130\u201313\u2013235088\u20134 ", "9780132350884"),
            ("0132350882", "9780132350884"),
            ("0-8044-2957-X", "9780804429573"),
            ("080442957x", "9780804429573"),
            ("9791034304554", "9791034304554"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_isbn(raw), expected)

    def test_invalid(self):
        """Wrong lengths, check digits, prefixes and non-ASCII digits are rejected."""
        for raw, reason in (
            ("", "10 or 13 digits"),
            ("12345", "10 or 13 digits"),
            ("97801323508X4", "10 or 13 digits"),
            ("\u0669780132350884", "10 or 13 digits"),
            ("9780132350885", "wrong digit"),
            ("0132350883", "wrong digit"),
            ("4006381333931", "isn't an ISBN"),
        ):
            with self.subTest(raw=raw), self.assertRaisesMessage(ValueError, reason):
                normalize_isbn(raw)
