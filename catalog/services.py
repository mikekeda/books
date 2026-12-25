"""Finding books: in our own catalog first, online only if we don't have them."""

import logging
from dataclasses import asdict
from datetime import timedelta

from django.utils import timezone

from catalog.lookup import Record, lookup
from catalog.models import Book

ASK_AGAIN_AFTER = timedelta(minutes=10)

logger = logging.getLogger(__name__)


def _details(record: Record) -> dict:
    details = asdict(record)
    exact_edition = details.pop("exact_edition")
    return {**details, "needs_check": not (record.authors and exact_edition)}


def find_book(isbn: str) -> tuple[Book | None, list[str]]:
    """Return the book with this ISBN-13 and, if it had to be looked up, the catalogs that failed to answer."""
    book = Book.objects.filter(isbn=isbn).first()
    if book:
        return book, []

    result = lookup(isbn)
    if result.record:
        answers = {
            "api_data": result.raw,
            "unavailable_sources": result.unavailable,
            "api_fetched_at": timezone.now(),
        }
        # The lookup took a while. If somebody else added the book in the meantime, theirs stays.
        book, _ = Book.objects.get_or_create(isbn=isbn, defaults={**_details(result.record), **answers})
    elif not result.unavailable:
        logger.warning("No online catalog knows %s. An admin can add it.", isbn)
    return book, result.unavailable


def ask_unavailable_sources(book: Book) -> None:
    """
    Fill what is missing because an online catalog was down when the book was looked up.

    Details that are there stay, unless they were doubtful and now we have good ones.
    """
    if not book.unavailable_sources or book.api_fetched_at > timezone.now() - ASK_AGAIN_AFTER:
        return

    result = lookup(book.isbn)
    book.refresh_from_db()  # The lookup took a while, and an admin may have corrected the book.
    if result.record and result.record.authors and result.record.exact_edition:
        for name, value in _details(result.record).items():  # The last one is needs_check.
            if book.needs_check or not getattr(book, name):
                setattr(book, name, value)
    book.api_data = {**book.api_data, **result.raw}
    book.unavailable_sources = result.unavailable
    book.api_fetched_at = timezone.now()
    book.save()
