"""Admin for the catalog app."""

from django.contrib import admin

from catalog.forms import BookForm
from catalog.models import Book, LibraryEntry


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    """The only place to change books, because all users share them."""

    list_display = ("title", "authors", "isbn", "needs_check", "created_at")
    list_filter = ("needs_check",)
    search_fields = ("title", "isbn")
    # The same rules as in the app: one author per line, ISBNs in one form and small covers.
    form = BookForm
    fields = (*BookForm.Meta.fields, "needs_check", "cover_url", "google_url")
    fields += ("unavailable_sources", "api_data", "api_fetched_at", "created_at", "updated_at")
    readonly_fields = fields[fields.index("cover_url") :]


@admin.register(LibraryEntry)
class LibraryEntryAdmin(admin.ModelAdmin):
    """See who has which book."""

    list_display = ("book", "user", "added_at")
    list_filter = ("user",)
    autocomplete_fields = ("book",)
