"""
Views for the catalog app.

The LoginRequired middleware asks for a login on every page. Each view only ever touches the library of the user
who is logged in: apart from adding books, everything goes through _own_entry(). Books are changed in the admin only.
"""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from catalog.covers import keep_online_cover
from catalog.forms import BookForm
from catalog.isbn import normalize_isbn
from catalog.models import LibraryEntry
from catalog.search import SORTS, search
from catalog.services import ask_unavailable_sources, find_book

BOOKS_PER_PAGE = 60


def _own_entry(request: HttpRequest, book_id: int) -> LibraryEntry:
    return get_object_or_404(LibraryEntry.objects.select_related("book"), user=request.user, book_id=book_id)


@require_GET
def library(request: HttpRequest) -> HttpResponse:
    """The user's books as a grid of covers, with search and sorting."""
    entries = LibraryEntry.objects.filter(user=request.user).select_related("book").defer("book__api_data")
    total = entries.count()
    # Every word makes the search slower, and nobody types more than this.
    query = request.GET.get("q", "").replace("\x00", "").strip()[:100]
    if query:
        entries = search(entries, query)

    if request.GET.get("sort") in SORTS:
        request.session["sort"] = request.GET["sort"]
    sort = request.session.get("sort", "added")
    page = Paginator(entries.order_by(*SORTS[sort][1]), BOOKS_PER_PAGE).get_page(request.GET.get("page"))
    context = {
        "page": page,
        "query": query,
        "total": total,
        "sort": sort,
        "sorts": [(name, label) for name, (label, _) in SORTS.items()],
    }
    return render(request, "catalog/library.html", context)


@require_GET
def scan(request: HttpRequest) -> HttpResponse:
    """Page that scans barcodes and adds books. A link can fill in an ISBN, but the user has to send it."""
    return render(request, "catalog/scan.html", {"isbn": request.GET.get("isbn", "")})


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
        by_hand_url = f"{reverse('new_book')}?{urlencode({'isbn': isbn})}"
        return JsonResponse({"isbn": isbn, "book": None, "unavailable": unavailable, "by_hand_url": by_hand_url})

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
                "url": reverse("book", args=[book.pk]),
                "undo_url": reverse("undo_scan", args=[book.pk]),
                "complete_url": reverse("complete_book", args=[book.pk]) if book.is_incomplete else None,
            },
        }
    )


@require_POST
def undo_scan(request: HttpRequest, book_id: int) -> JsonResponse:
    """Take a book that was just scanned out of the user's library again."""
    _own_entry(request, book_id).delete()
    return JsonResponse({"removed": True})


@require_http_methods(["GET", "POST"])
def new_book(request: HttpRequest) -> HttpResponse:
    """Add a book by hand, when it has no barcode or no catalog knows it."""
    form = BookForm(request.POST or None, request.FILES or None, initial={"isbn": request.GET.get("isbn", "")})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            book = form.save()
            LibraryEntry.objects.create(user=request.user, book=book)
        messages.success(request, "Added.")
        return redirect("book", book_id=book.pk)
    return render(request, "catalog/book_form.html", {"form": form})


@require_GET
def book_detail(request: HttpRequest, book_id: int) -> HttpResponse:
    """One of the user's books."""
    return render(request, "catalog/book.html", {"entry": _own_entry(request, book_id)})


@require_POST
def complete_book(request: HttpRequest, book_id: int) -> JsonResponse:
    """
    Get what is still missing from the online catalogs for one of the user's books.

    This can be slow, so pages call it in the background and nobody waits for it.
    """
    book = _own_entry(request, book_id).book
    ask_unavailable_sources(book)
    keep_online_cover(book)
    return JsonResponse({"complete": not book.is_incomplete})


@require_POST
def remove_book(request: HttpRequest, book_id: int) -> HttpResponse:
    """Take a book out of the user's library. Its details stay, so adding it again needs no online lookup."""
    entry = _own_entry(request, book_id)
    entry.delete()
    messages.success(request, f"Removed “{entry.book.title}”.")
    return redirect("library")
