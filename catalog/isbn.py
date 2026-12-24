"""ISBN parsing and validation."""

import re


def _isbn13_check_digit(first12: str) -> str:
    total = sum(int(digit) * (3 if index % 2 else 1) for index, digit in enumerate(first12))
    return str(-total % 10)


def _is_valid_isbn10(isbn: str) -> bool:
    values = [10 if char == "X" else int(char) for char in isbn]
    return sum(value * (10 - index) for index, value in enumerate(values)) % 11 == 0


def normalize_isbn(raw: str) -> str:
    """Return the 13-digit form of an ISBN-10 or ISBN-13, or raise ValueError with a readable reason."""
    isbn = re.sub(r"[\s\-\u2010-\u2015]", "", raw).upper()

    if re.fullmatch(r"[0-9]{9}[0-9X]", isbn):
        if not _is_valid_isbn10(isbn):
            raise ValueError("That ISBN has a wrong digit. Please check it.")
        return f"978{isbn[:9]}{_isbn13_check_digit(f'978{isbn[:9]}')}"

    if re.fullmatch(r"[0-9]{13}", isbn):
        if not isbn.startswith(("978", "979")):
            raise ValueError("That barcode isn't an ISBN. Book barcodes start with 978 or 979.")
        if isbn[12] != _isbn13_check_digit(isbn[:12]):
            raise ValueError("That ISBN has a wrong digit. Please check it.")
        return isbn

    raise ValueError("An ISBN has 10 or 13 digits.")
