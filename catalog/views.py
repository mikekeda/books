"""
Views for the catalog app.

The LoginRequired middleware asks for a login on every page here but the homepage and the pages of books, which can be
shared. Each view only ever touches the library of the user who is logged in: apart from adding books, every change
goes through _own_entry(). Only the admin can add a book that no online catalog knows, or change one.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_safe

from catalog.covers import keep_online_cover
from catalog.isbn import normalize_isbn
from catalog.models import Book, LibraryEntry
from catalog.search import SORTS, search
from catalog.services import ask_unavailable_sources, find_book


def _own_entry(request: HttpRequest, isbn: str) -> LibraryEntry:
    return get_object_or_404(LibraryEntry.objects.select_related("book"), user=request.user, book__isbn=isbn)


@login_not_required
@require_safe
def library(request: HttpRequest) -> HttpResponse:
    """The user's books as a grid of covers, with search and sorting. Visitors see what the app is."""
    if not request.user.is_authenticated:
        return render(request, "catalog/home.html")

    entries = LibraryEntry.objects.filter(user=request.user).select_related("book").defer("book__api_data")
    total = entries.count()
    # Every word makes the search slower, and nobody types more than this.
    query = request.GET.get("q", "").replace("\x00", "").strip()[:100]
    if query:
        entries = search(entries, query)

    if request.GET.get("sort") in SORTS:
        request.session["sort"] = request.GET["sort"]
    sort = request.session.get("sort", "added")
    context = {
        "entries": entries.order_by(*SORTS[sort][1]),
        "query": query,
        "total": total,
        "sort": sort,
        "sorts": [(name, label) for name, (label, _) in SORTS.items()],
    }
    return render(request, "catalog/library.html", context)


@require_GET
def scan(request: HttpRequest) -> HttpResponse:
    """Page that scans barcodes and adds books."""
    return render(request, "catalog/scan.html")


@require_POST
def scan_isbn(request: HttpRequest) -> JsonResponse:
    """
    Put the book with this ISBN into the user's library and describe it for the scan page.

    There is no question in between: people scan their own books, and the page offers to undo it.
    """
    try:
        isbn = normalize_isbn(request.POST.get("isbn", ""))
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    book, unavailable = find_book(isbn)
    if not book:
        return JsonResponse({"isbn": isbn, "book": None, "unavailable": unavailable})

    _, added = LibraryEntry.objects.get_or_create(user=request.user, book=book)
    return JsonResponse(
        {
            "isbn": isbn,
            "added": added,
            "book": {
                "title": book.full_title,
                "authors": ", ".join(book.authors),
                "cover": book.cover_src,
                "warning": book.warning,
                "google_url": book.google_url,
                "url": reverse("book", args=[isbn]),
                "undo_url": reverse("undo_scan", args=[isbn]),
                "complete_url": reverse("complete_book", args=[isbn]) if book.is_incomplete else None,
            },
        }
    )


@require_POST
def undo_scan(request: HttpRequest, isbn: str) -> JsonResponse:
    """Take a book that was just scanned out of the user's library again."""
    _own_entry(request, isbn).delete()
    return JsonResponse({"removed": True})


@login_not_required
@require_safe
def book_detail(request: HttpRequest, isbn: str) -> HttpResponse:
    """A book, for everybody who has the link. The page never tells whether other users have it."""
    book = get_object_or_404(Book, isbn=isbn)
    entry = book.entries.filter(user=request.user.pk).first()
    cover_address = request.build_absolute_uri(book.cover_src)
    return render(request, "catalog/book.html", {"book": book, "entry": entry, "cover_address": cover_address})


@require_POST
def add_book(request: HttpRequest, isbn: str) -> HttpResponse:
    """Put a book from a shared link into the user's library."""
    LibraryEntry.objects.get_or_create(user=request.user, book=get_object_or_404(Book, isbn=isbn))
    return redirect("book", isbn)


@require_POST
def complete_book(request: HttpRequest, isbn: str) -> JsonResponse:
    """
    Get what is still missing from the online catalogs for one of the user's books.

    This can be slow, so pages call it in the background and nobody waits for it.
    """
    book = _own_entry(request, isbn).book
    ask_unavailable_sources(book)
    keep_online_cover(book)
    return JsonResponse({"complete": not book.is_incomplete})


@require_POST
def remove_book(request: HttpRequest, isbn: str) -> HttpResponse:
    """Take a book out of the user's library. Its details stay, so adding it again needs no online lookup."""
    entry = _own_entry(request, isbn)
    entry.delete()
    messages.success(request, f"Removed “{entry.book.title}”.")
    return redirect("book", isbn)
