"""Finding books: in our own catalog first, online only if we don't have them."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from catalog.lookup import Result, lookup
from catalog.models import Book

ASK_AGAIN_AFTER = timedelta(minutes=10)


def _details(result: Result) -> dict:
    record = result.record
    return {
        "title": record.title,
        "subtitle": record.subtitle,
        "authors": record.authors,
        "publisher": record.publisher,
        "published": record.published,
        "pages": record.pages,
        "cover_url": record.cover_url,
        "google_url": record.google_url,
        "needs_check": not record.authors or not record.exact_edition,
    }


def _is_settled(book: Book | None) -> bool:
    """Whether to keep the details as they are. Doubtful ones that nobody has added may be replaced."""
    return book is not None and (not book.needs_check or book.entries.exists())


def find_book(isbn: str) -> tuple[Book | None, list[str]]:
    """Return the book with this ISBN-13 and, if it had to be looked up, the catalogs that failed to answer."""
    book = Book.objects.filter(isbn=isbn).first()
    if _is_settled(book):
        return book, []

    result = lookup(isbn)
    if not result.record:
        return book, result.unavailable

    with transaction.atomic():
        # The lookup took a while. Don't overwrite what somebody else saved or corrected in the meantime.
        book = Book.objects.select_for_update().filter(isbn=isbn).first()
        if not _is_settled(book):
            answers = {
                "api_data": result.raw,
                "unavailable_sources": result.unavailable,
                "api_fetched_at": timezone.now(),
            }
            book, _ = Book.objects.update_or_create(isbn=isbn, defaults={**_details(result), **answers})
    return book, result.unavailable


def ask_unavailable_sources(book: Book) -> None:
    """
    Fill what is missing because an online catalog was down when the book was looked up.

    Details that are there stay, unless they were doubtful and now we have good ones.
    """
    if not book.isbn or not book.unavailable_sources or book.api_fetched_at > timezone.now() - ASK_AGAIN_AFTER:
        return

    result = lookup(book.isbn)
    with transaction.atomic():
        current = Book.objects.select_for_update().get(pk=book.pk)
        if result.record and result.record.authors and result.record.exact_edition:
            for name, value in _details(result).items():
                if current.needs_check or not getattr(current, name):
                    setattr(current, name, value)
            current.needs_check = False
        current.api_data = {**current.api_data, **result.raw}
        current.unavailable_sources = result.unavailable
        current.api_fetched_at = timezone.now()
        current.save()
    book.refresh_from_db()
